import csv, io, json, re
from datetime import datetime, timezone, timedelta
from .db import *
from .providers import *

def import_csv(db,text):
    rows=csv.DictReader(io.StringIO(text.lstrip('\ufeff')))
    if not rows.fieldnames or 'company' not in rows.fieldnames:
        raise ValueError('CSV needs a company column')
    counts={'added':0,'skipped':0,'invalid':0}
    for row in rows:
        try:
            # Imported verification is an explicit operator assertion, not a deliverability check.
            row['verified']=str(row.get('verified','')).lower() in {'true','yes','1','verified'}
            row['source']='CSV import'
            key=add_lead(db,row)
            counts['added' if key else 'skipped']+=1
        except ValueError: counts['invalid']+=1
    return counts

def verify_contact(db,lead_id,address,domain):
    email=email_address(address); domain=domain_name(domain)
    if not work_email(email,domain): raise ValueError('A company-domain business email is required')
    with tx(db):
        lead=db.execute('SELECT status FROM leads WHERE id=?',(lead_id,)).fetchone()
        if not lead or lead['status'] not in ('NEW','CONTACT_REVIEW','RESEARCH_REVIEW'):
            raise ValueError('Only an unprepared lead can be verified')
        if db.execute('SELECT 1 FROM suppression WHERE email=?',(email,)).fetchone(): raise ValueError('Address suppressed')
        if db.execute('SELECT 1 FROM leads WHERE email=? AND id<>?',(email,lead_id)).fetchone(): raise ValueError('Duplicate email')
        db.execute("UPDATE leads SET email=?,domain=?,verified=1,status='NEW',research_state='',next_prepare_at='',evidence='[]',reason='',updated_at=? WHERE id=?",(email,domain,now(),lead_id))
        log(db,'manual_verification','Operator confirmed business email',lead_id)

def prepare(db,c):
    ready=db.execute("SELECT * FROM leads WHERE campaign_id=1 AND EXISTS(SELECT 1 FROM campaigns WHERE id=1 AND status='ACTIVE') AND status='NEW' AND verified=1 AND email IS NOT NULL ORDER BY id LIMIT ?",(c.discovery_limit,)).fetchall()
    n=0
    for lead in ready:
        evidence=[]; ai=None
        if c.resolved_research_mode()=='brave' and c.brave_key and lead['domain'] and consume(db,c,'research',c.research_limit):
            try: evidence=research(c,lead)
            except ProviderError as err:
                with tx(db): log(db,'research_error',str(err),lead['id'])
        if evidence and c.ai_key and c.ai_model and consume(db,c,'ai',c.ai_limit):
            try: ai=ai_personalize(c,lead,evidence)
            except ProviderError as err:
                with tx(db): log(db,'ai_error',str(err),lead['id'])
        # Generic safe fallback, with all drafts awaiting explicit approval.
        greeting='Hi '+(lead['name'].split()[0] if lead['name'].split() else 'there')+','
        signature=f"{c.sender_name}\n{c.brand}"
        opening=ai['opening'] if ai else f"I'm reaching out to {lead['company']} about business workflow automation."
        opportunity=ai['opportunity'] if ai else "Would it be useful to explore whether repetitive document or reporting workflows could be automated?"
        body=f"{greeting}\n\n{opening}\n\nI offer {c.offer.rstrip('.')}. {opportunity}\n\nWould you be open to a brief conversation to see if there is a fit?\n\n{signature}"
        messages=[(f"Workflow automation at {lead['company']}",body)]
        if c.max_followups>=1:
            messages.append((f"Re: {messages[0][0]}",f"{greeting}\n\nFollowing up on my note about automation. If there is a repetitive operational process worth looking at, I'm happy to discuss it. Is a quick conversation relevant?\n\n{signature}"))
        if c.max_followups>=2:
            messages.append((f"Re: {messages[0][0]}",f"{greeting}\n\nI'll close the loop here. If workflow automation becomes relevant later, feel free to reach out.\n\n{signature}"))
        score=ai['fit'] if ai else 50
        reason=f"AI assessed fit using source {ai['evidence_index']+1}; review required." if ai else 'Generic introduction; no verified personalized finding. Review required.'
        with tx(db):
            updated=db.execute("UPDATE leads SET status='REVIEW',evidence=?,score=?,reason=?,updated_at=? WHERE id=? AND status='NEW'",(json.dumps(evidence),score,reason,now(),lead['id'])).rowcount
            if not updated: continue
            for step,(subject,body) in enumerate(messages):
                db.execute("INSERT INTO messages(lead_id,step,subject,body,status) VALUES(?,?,?,?,'DRAFT')",(lead['id'],step,subject[:200],body))
            log(db,'draft_created',reason,lead['id'])
            n+=1
    return n

def edit_draft(db,lead_id,step,subject,body):
    subject=str(subject).strip(); body=str(body).strip()
    if not subject or not body or len(subject)>200 or len(body)>5000 or '\r' in subject or '\n' in subject:
        raise ValueError('Invalid subject or body')
    with tx(db):
        if not db.execute("UPDATE messages SET subject=?,body=? WHERE lead_id=? AND step=? AND status='DRAFT'",(subject,body,lead_id,step)).rowcount:
            raise ValueError('Draft not editable')
        db.execute('UPDATE leads SET batch_eligible=0 WHERE id=?',(lead_id,))
        log(db,'draft_edited',f'Step {step}',lead_id)

def approve(db,lead_id):
    with tx(db): _approve(db,lead_id)

def _approve(db,lead_id):
    lead=db.execute('SELECT * FROM leads WHERE id=?',(lead_id,)).fetchone()
    if not lead or lead['status']!='REVIEW' or not lead['verified'] or not work_email(lead['email'],lead['domain']):
        raise ValueError('Lead must have a verified business address and reviewed drafts')
    if db.execute('SELECT 1 FROM suppression WHERE email=?',(lead['email'],)).fetchone(): raise ValueError('Address suppressed')
    if not db.execute("SELECT 1 FROM messages WHERE lead_id=? AND step=0 AND status='DRAFT'",(lead_id,)).fetchone():
        raise ValueError('No draft')
    # One active or previously contacted person at a company; avoid duplicate company outreach.
    if db.execute("""SELECT 1 FROM leads WHERE domain=? AND id<>? AND status IN
        ('APPROVED','ACTIVE','REPLIED','INTERESTED','NOT_INTERESTED','BOUNCED','COMPLETE','SUPPRESSED','SEND_REVIEW')""",(lead['domain'],lead_id)).fetchone():
        raise ValueError('Another contact at this company is already approved or contacted')
    db.execute("UPDATE messages SET status=CASE WHEN step=0 THEN 'QUEUED' ELSE 'WAITING' END,due_at=CASE WHEN step=0 THEN ? END WHERE lead_id=? AND status='DRAFT'",(now(),lead_id))
    db.execute("UPDATE leads SET status='APPROVED',updated_at=? WHERE id=?",(now(),lead_id))
    log(db,'sequence_approved','Operator approved all displayed messages',lead_id)

def manual_stop(db,lead_id,kind):
    choices={'reject':('REJECTED',False),'suppress':('SUPPRESSED',True),'interested':('INTERESTED',False),
             'not_interested':('NOT_INTERESTED',True),'replied':('REPLIED',False)}
    if kind not in choices: raise ValueError('Unknown action')
    status,suppression=choices[kind]
    with tx(db): stop(db,lead_id,status,'Operator marked '+kind,suppression)

def summary(db):
    stats={r['status']:r['n'] for r in db.execute('SELECT status,count(*) n FROM leads GROUP BY status')}
    stats['TOTAL']=sum(stats.values())
    stats['SENT_MESSAGES']=db.execute("SELECT count(*) FROM messages WHERE status='SENT'").fetchone()[0]
    return stats

def snapshot(db,limit=500):
    leads=[]
    for row in db.execute('SELECT * FROM leads ORDER BY id DESC LIMIT ?',(limit,)):
        item=dict(row);item['evidence']=json.loads(item['evidence'])
        item['messages']=[dict(m) for m in db.execute('SELECT * FROM messages WHERE lead_id=? ORDER BY step',(row['id'],))]
        leads.append(item)
    events=[dict(r) for r in db.execute('SELECT * FROM events ORDER BY id DESC LIMIT 50')]
    return {'stats':summary(db),'leads':leads,'events':events}


def campaign_snapshot(db,cid,page,query,status):
    stats={r['status']:r['n'] for r in db.execute('SELECT status,count(*) n FROM leads WHERE campaign_id=? GROUP BY status',(cid,))}
    stats['TOTAL']=sum(stats.values())
    stats['SENT_MESSAGES']=db.execute("SELECT count(*) FROM messages m JOIN leads l ON l.id=m.lead_id WHERE l.campaign_id=? AND m.status='SENT'",(cid,)).fetchone()[0]
    stats['UNVERIFIED']=db.execute("SELECT count(*) FROM leads WHERE campaign_id=? AND verified=0",(cid,)).fetchone()[0]
    filters,params=lead_filters(cid,query,status)
    total=db.execute('SELECT count(*) FROM leads WHERE '+filters,params).fetchone()[0]
    pages=max(1,(total+49)//50);page=min(page,pages)
    leads=[]
    for row in db.execute('SELECT * FROM leads WHERE '+filters+' ORDER BY id DESC LIMIT 50 OFFSET ?',(*params,(page-1)*50)):
        item=dict(row);item['evidence']=json.loads(item['evidence'])
        item['messages']=[dict(m) for m in db.execute('SELECT * FROM messages WHERE lead_id=? ORDER BY step',(row['id'],))]
        leads.append(item)
    usage=dict(db.execute("""SELECT count(*) requests,coalesce(sum(input_tokens),0) input_tokens,
        coalesce(sum(output_tokens),0) output_tokens,sum(estimated_inr) estimated_inr,
        sum(CASE WHEN estimated_inr IS NULL THEN 1 ELSE 0 END) unpriced
        FROM usage_records WHERE campaign_id=?""",(cid,)).fetchone())
    events=[dict(r) for r in db.execute('SELECT e.* FROM events e LEFT JOIN leads l ON l.id=e.lead_id WHERE l.campaign_id=? OR e.lead_id IS NULL ORDER BY e.id DESC LIMIT 50',(cid,))]
    return {'stats':stats,'leads':leads,'events':events,'page':page,'pages':pages,'filtered_total':total,'usage':usage}


def lead_filters(cid,query,status):
    filters="campaign_id=?"; params=[cid]
    if query:
        filters+=" AND (company LIKE ? OR name LIKE ? OR email LIKE ? OR domain LIKE ?)";params.extend(['%'+query[:100]+'%']*4)
    if status=='UNVERIFIED': filters+=' AND verified=0'
    elif status=='SCHEDULED':
        filters+=" AND status NOT IN ('REJECTED','SUPPRESSED','REPLIED','INTERESTED','NOT_INTERESTED','BOUNCED','COMPLETE','SEND_REVIEW') AND ((scheduled_at>? AND NOT EXISTS(SELECT 1 FROM messages m WHERE m.lead_id=leads.id AND m.step=0 AND m.status='SENT')) OR EXISTS(SELECT 1 FROM messages m WHERE m.lead_id=leads.id AND m.status IN ('DRAFT','QUEUED','WAITING') AND m.scheduled_at>?))"
        params.extend([now(),now()])
    elif status!='ALL': filters+=' AND status=?';params.append(status)
    return filters,params
