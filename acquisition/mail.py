import email, email.policy, imaplib, smtplib, ssl, re
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr
from datetime import datetime, timezone, timedelta
from .db import *

def configuration_error(c):
    if not c.live_send: return 'Live sending is disabled (dry run)'
    if not (email_address(c.sender_email) and c.brand.strip() and c.brand!='Your business' and c.postal_address.strip()):
        return 'Set a real sender address, business name and postal address'
    if not all((c.smtp_host,c.smtp_user,c.smtp_password,c.imap_host,c.imap_user,c.imap_password)):
        return 'SMTP and IMAP credentials are both required'
    return ''

def email_object(c,lead,msg,previous_id=None):
    value=EmailMessage()
    value['From']=formataddr((c.sender_name,c.sender_email))
    value['To']=lead['email']
    value['Subject']=msg['subject']
    value['Message-ID']=msg['message_id']
    value['Reply-To']=c.sender_email
    if previous_id:
        value['In-Reply-To']=previous_id; value['References']=previous_id
    value.set_content(msg['body']+f"\n\n{c.postal_address}\nIf you prefer not to hear from me, just reply 'unsubscribe'.")
    return value

def smtp_send(c,lead,msg,previous_id=None):
    context=ssl.create_default_context()
    cls=smtplib.SMTP_SSL if c.smtp_ssl else smtplib.SMTP
    args={'timeout':25}
    if c.smtp_ssl: args['context']=context
    with cls(c.smtp_host,c.smtp_port,**args) as connection:
        if not c.smtp_ssl:
            connection.ehlo(); connection.starttls(context=context); connection.ehlo()
        connection.login(c.smtp_user,c.smtp_password)
        result=connection.send_message(email_object(c,lead,msg,previous_id))
        if result: raise RuntimeError('SMTP rejected recipient')

def body_text(message):
    texts=[]
    for part in message.walk():
        if part.get_content_type()=='text/plain' and part.get_content_disposition()!='attachment':
            try: texts.append(str(part.get_content())[:5000])
            except Exception: continue
    return '\n'.join(texts)[:10000]

def classify(msg):
    text=body_text(msg)
    # Match only the new portion above common quote markers.
    content=re.split(r'(?im)^\s*(?:>+|On .+ wrote:|From:|-----Original Message-----)',text,maxsplit=1)[0]
    if msg.get_content_type()=='multipart/report' or re.search(r'mailer-daemon|postmaster',str(msg.get('From','')),re.I):
        return 'BOUNCED',True
    if re.search(r'\b(unsubscribe|remove me|stop (?:emailing|contacting)|do not contact|not interested|no thanks)\b',content,re.I):
        return 'NOT_INTERESTED',True
    if re.search(r'\b(yes,? interested|schedule a (?:call|meeting)|book a (?:call|meeting)|let.s talk|send me (?:details|more information))\b',content,re.I):
        return 'INTERESTED',False
    return 'REPLIED',False

def record_inbound(db,msg):
    sender=email_address(parseaddr(str(msg.get('From','')))[1])
    refs=str(msg.get('In-Reply-To',''))+' '+str(msg.get('References',''))
    refs=re.findall(r'<[^<>\s]+>',refs)
    leads={}
    if sender:
        for lead in db.execute("SELECT * FROM leads WHERE email=? AND status NOT IN ('REJECTED','SUPPRESSED')",(sender,)):
            # Stop even if a prospect writes a new thread after approval.
            if lead['status'] not in ('NEW','CONTACT_REVIEW','REVIEW'): leads[lead['id']]=lead
    for ref in refs[:50]:
        row=db.execute('SELECT leads.* FROM leads JOIN messages ON messages.lead_id=leads.id WHERE messages.message_id=?',(ref,)).fetchone()
        if row: leads[row['id']]=row
    status,suppression=classify(msg)
    if status=='BOUNCED':
        for part in msg.walk():
            if part.get_content_type()=='message/delivery-status':
                for block in part.get_payload() if isinstance(part.get_payload(),list) else []:
                    raw=str(block.get('Final-Recipient','')).split(';')[-1].strip()
                    address=email_address(raw)
                    if address:
                        row=db.execute('SELECT * FROM leads WHERE email=?',(address,)).fetchone()
                        if row: leads[row['id']]=row
    hits=0
    for lead in leads.values():
        if lead['status'] in ('SUPPRESSED','NOT_INTERESTED','BOUNCED','REJECTED'): continue
        if status!='BOUNCED' and sender!=lead['email']:
            # Never let a spoofed reply header from an unrelated sender classify a lead.
            continue
        stop(db,lead['id'],status,'Inbound reply detected; sequence stopped',suppression)
        hits+=1
    return hits

def sync_inbox(db,c):
    # Use the sending mailbox (or a reply-receiving inbox). Never advance the cursor on a failed fetch.
    if not all((c.imap_host,c.imap_user,c.imap_password)): raise RuntimeError('IMAP not configured')
    with imaplib.IMAP4_SSL(c.imap_host,c.imap_port,ssl_context=ssl.create_default_context(),timeout=25) as connection:
        connection.login(c.imap_user,c.imap_password)
        status,_=connection.select('INBOX',readonly=True)
        if status!='OK': raise RuntimeError('Unable to read inbox')
        _,validity=connection.response('UIDVALIDITY')
        if not validity or not validity[0]: raise RuntimeError('IMAP UIDVALIDITY unavailable')
        mailbox=c.imap_host+'|'+c.imap_user+'|'+validity[0].decode()
        cursor=int(setting(db,'imap_cursor:'+mailbox,'0'))
        # First sync scans the last 30 days; subsequent syncs are incremental.
        if cursor:
            status,data=connection.uid('SEARCH',None,'UID',f'{cursor+1}:*')
        else:
            since=(datetime.now(timezone.utc)-timedelta(days=30)).strftime('%d-%b-%Y')
            status,data=connection.uid('SEARCH',None,'SINCE',since)
        if status!='OK': raise RuntimeError('IMAP search failed')
        ids=sorted(int(x) for x in (data[0] or b'').split() if int(x)>cursor)
        if len(ids)>2000: raise RuntimeError('Mailbox backlog exceeds 2000; use a dedicated outreach inbox')
        hits=0
        for uid in ids:
            if db.execute('SELECT 1 FROM receipts WHERE mailbox=? AND uid=?',(mailbox,str(uid))).fetchone(): continue
            status,data=connection.uid('FETCH',str(uid),'(BODY.PEEK[])')
            if status!='OK': raise RuntimeError('IMAP fetch failed')
            raw=next((part[1] for part in data if isinstance(part,tuple) and isinstance(part[1],bytes)),None)
            if raw is None: raise RuntimeError('IMAP message missing')
            message=email.message_from_bytes(raw,policy=email.policy.default)
            with tx(db):
                hits+=record_inbound(db,message)
                db.execute('INSERT OR IGNORE INTO receipts VALUES(?,?)',(mailbox,str(uid)))
                set_setting(db,'imap_cursor:'+mailbox,uid)
        with tx(db):
            set_setting(db,'last_inbox_sync',now())
        return hits

def recover_uncertain(db):
    with tx(db):
        rows=db.execute("SELECT * FROM messages WHERE status='SENDING'").fetchall()
        for row in rows:
            db.execute("UPDATE messages SET status='UNCERTAIN',error='Interrupted during SMTP submission; check mailbox manually' WHERE id=?",(row['id'],))
            db.execute("UPDATE leads SET status='SEND_REVIEW',updated_at=? WHERE id=? AND status IN ('APPROVED','ACTIVE')",(now(),row['lead_id']))
            log(db,'send_uncertain','Interrupted SMTP; never automatically retried',row['lead_id'])

def dispatch(db,c,send=smtp_send,poll=sync_inbox):
    error=configuration_error(c)
    if error: return {'sent':0,'note':error}
    # Fail closed if the inbox cannot be checked immediately before a delivery.
    replies=poll(db,c)
    day=local_day(c)
    with tx(db):
        db.execute('INSERT OR IGNORE INTO counters VALUES(?,?,0)',(day,'send'))
        current=db.execute('SELECT count FROM counters WHERE day=? AND action=?',(day,'send')).fetchone()[0]
        if current>=c.daily_send_limit: return {'sent':0,'note':'Daily send limit reached','replies':replies}
        latest=setting(db,'last_send_attempt')
        current_time=datetime.now(timezone.utc)
        if latest and current_time-datetime.fromisoformat(latest)<timedelta(seconds=c.min_send_interval):
            return {'sent':0,'note':'Waiting for send interval','replies':replies}
        msg=db.execute("""SELECT m.* FROM messages m JOIN leads l ON l.id=m.lead_id JOIN campaigns c ON c.id=l.campaign_id
            WHERE m.status='QUEUED' AND COALESCE(NULLIF(m.scheduled_at,''),NULLIF(CASE WHEN m.step=0 THEN l.scheduled_at ELSE '' END,''),m.due_at)<=? AND l.status IN ('APPROVED','ACTIVE') AND l.verified=1
            AND c.status='ACTIVE' AND (c.scheduled_at='' OR c.scheduled_at<=strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
            AND NOT EXISTS(SELECT 1 FROM suppression s WHERE s.email=l.email)
            ORDER BY COALESCE(NULLIF(m.scheduled_at,''),NULLIF(CASE WHEN m.step=0 THEN l.scheduled_at ELSE '' END,''),m.due_at),m.id LIMIT 1""",(now(),)).fetchone()
        if not msg: return {'sent':0,'replies':replies}
        lead=db.execute('SELECT * FROM leads WHERE id=?',(msg['lead_id'],)).fetchone()
        if not work_email(lead['email'],lead['domain']) or lead['domain'].split('.')[-1] in ('invalid','test','example','localhost'):
            stop(db,lead['id'],'REJECTED','Business address failed validation')
            return {'sent':0,'replies':replies}
        mid=make_msgid(domain=c.sender_email.rsplit('@',1)[1])
        db.execute("UPDATE messages SET status='SENDING',message_id=? WHERE id=?",(mid,msg['id']))
        db.execute('UPDATE counters SET count=count+1 WHERE day=? AND action=?',(day,'send'))
        set_setting(db,'last_send_attempt',now())
        prev=db.execute("SELECT message_id FROM messages WHERE lead_id=? AND step<? AND status='SENT' ORDER BY step DESC LIMIT 1",(lead['id'],msg['step'])).fetchone()
        msg=dict(msg); msg['message_id']=mid
    try:
        send(c,lead,msg,prev[0] if prev else None)
    except Exception:
        # SMTP response may be lost after delivery: do not blindly retry.
        with tx(db):
            db.execute("UPDATE messages SET status='UNCERTAIN',error='SMTP unsuccessful or ambiguous; inspect manually' WHERE id=?",(msg['id'],))
            db.execute("UPDATE leads SET status='SEND_REVIEW',updated_at=? WHERE id=?",(now(),lead['id']))
            log(db,'send_uncertain','SMTP unsuccessful or ambiguous; automatic sequence halted',lead['id'])
        return {'sent':0,'note':'SMTP requires review','replies':replies}
    with tx(db):
        db.execute("UPDATE messages SET status='SENT',sent_at=? WHERE id=?",(now(),msg['id']))
        next_step=db.execute("SELECT id FROM messages WHERE lead_id=? AND step=? AND status='WAITING'",(lead['id'],msg['step']+1)).fetchone()
        if next_step:
            gap=3 if msg['step']==0 else 4
            due=(datetime.now(timezone.utc)+timedelta(days=gap)).isoformat(timespec='seconds')
            db.execute("UPDATE messages SET status='QUEUED',due_at=? WHERE id=?",(due,next_step[0]))
        db.execute("UPDATE leads SET status=?,updated_at=? WHERE id=?",('ACTIVE' if next_step else 'COMPLETE',now(),lead['id']))
        log(db,'sent',f'Step {msg["step"]+1} accepted by SMTP (delivery not guaranteed)',lead['id'])
    return {'sent':1,'replies':replies}
