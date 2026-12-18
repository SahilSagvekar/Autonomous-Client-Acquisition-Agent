"""Explicit, campaign-scoped scheduling and group operations."""
from datetime import datetime, timezone
from .db import now, tx, log, TERMINAL
from .pipeline import lead_filters, verify_contact, manual_stop
from .campaigns import retry, update_notes

MAX_SELECTION = 5000
PENDING = ('DRAFT','QUEUED','WAITING')

def parse_schedule(value):
    if not isinstance(value,str) or not value:
        raise ValueError('Select a date and time')
    try:
        date = datetime.fromisoformat(value.replace('Z','+00:00'))
    except ValueError:
        raise ValueError('Invalid schedule date')
    if date.tzinfo is None or date <= datetime.now(timezone.utc):
        raise ValueError('Choose a future date with timezone')
    return date.astimezone(timezone.utc).isoformat(timespec='seconds')

def selection_ids(db,cid,query,status):
    if not db.execute('SELECT 1 FROM campaigns WHERE id=?',(cid,)).fetchone():
        raise ValueError('Campaign not found')
    filters,params=lead_filters(cid,query,status)
    ids=[r[0] for r in db.execute('SELECT id FROM leads WHERE '+filters+' ORDER BY id DESC LIMIT ?',(*params,MAX_SELECTION+1))]
    if len(ids)>MAX_SELECTION: raise ValueError('Select at most 5,000 prospects at once; narrow your filter')
    return ids

def validate_selection(db,cid,ids,limit=MAX_SELECTION):
    if not isinstance(ids,list) or not 1<=len(ids)<=limit or any(type(i)!=int or i<1 or i>2**63-1 for i in ids) or len(set(ids))!=len(ids):
        raise ValueError(f'Select 1–{limit} distinct prospects')
    rows=[]
    for i in ids:
        row=db.execute('SELECT * FROM leads WHERE id=? AND campaign_id=?',(i,cid)).fetchone()
        if not row: raise ValueError('Selection contains an unknown prospect or a different campaign')
        rows.append(row)
    return rows

def campaign_schedule(db,cid,value,clear=False):
    date='' if clear else parse_schedule(value)
    with tx(db):
        if not db.execute('UPDATE campaigns SET scheduled_at=? WHERE id=?',(date,cid)).rowcount:
            raise ValueError('Campaign not found')
        log(db,'campaign_schedule',f'{cid}: {date or "default timing"}')

def schedule(db,row,target,date):
    if row['status'] in TERMINAL or row['status']=='SEND_REVIEW':
        raise ValueError('Stopped, completed or uncertain sequence')
    messages=db.execute('SELECT * FROM messages WHERE lead_id=? ORDER BY step',(row['id'],)).fetchall()
    if target=='next':
        pending=next((m for m in messages if m['status'] in PENDING),None)
        step=pending['step'] if pending else 0
    else:
        step={'first':0,'followup1':1,'followup2':2}.get(target)
        if step is None: raise ValueError('Invalid email step')
    msg=next((m for m in messages if m['step']==step),None)
    if (msg and msg['status'] not in PENDING) or (not msg and (step!=0 or messages)):
        raise ValueError('Email already sent, stopped, or not yet drafted')
    with tx(db):
        if step==0:
            db.execute('UPDATE leads SET scheduled_at=?,updated_at=? WHERE id=?',(date,now(),row['id']))
        if msg:
            db.execute('UPDATE messages SET scheduled_at=? WHERE id=?',(date,msg['id']))
        log(db,'email_scheduled' if date else 'email_schedule_cleared',f'Step {step}: {date or "default timing"}',row['id'])

def replace_drafts(db,row,field,find,replacement):
    if row['status']!='REVIEW': raise ValueError('Only drafts awaiting approval can be edited')
    with tx(db):
        changes=[]
        for msg in db.execute("SELECT * FROM messages WHERE lead_id=? AND status='DRAFT'",(row['id'],)):
            old=msg[field]
            if find not in old: continue
            val=old.replace(find,replacement).strip()
            if not val or len(val)>(200 if field=='subject' else 5000) or (field=='subject' and ('\n' in val or '\r' in val)):
                raise ValueError('Replacement would produce an invalid draft')
            changes.append((val,msg['id']))
        if not changes: raise ValueError('Text not found in drafts')
        db.executemany(f'UPDATE messages SET {field}=? WHERE id=?',changes)
        db.execute('UPDATE leads SET batch_eligible=0 WHERE id=?',(row['id'],))
        log(db,'bulk_draft_edited',f'{len(changes)} drafts changed; manual approval required',row['id'])

def bulk_apply(db,cid,ids,data):
    if data.get('confirm') is not True: raise ValueError('Explicit group confirmation required')
    rows=validate_selection(db,cid,ids)
    action=data.get('action')
    valid={'schedule','clear_schedule','verify','retry','notes','replace','reject','suppress','interested','not_interested','replied'}
    if action not in valid: raise ValueError('Unknown group action')
    target=data.get('target','first')
    if action in ('schedule','clear_schedule') and target not in ('first','next','followup1','followup2'): raise ValueError('Invalid email step')
    date=parse_schedule(data.get('scheduled_at')) if action=='schedule' else ''
    notes=str(data.get('notes','')).strip()
    if action=='notes' and not 0<len(notes)<=1000: raise ValueError('Enter up to 1,000 characters of notes')
    field=data.get('field','body'); find=data.get('find',''); replacement=data.get('replacement','')
    if action=='replace' and (field not in ('subject','body') or not isinstance(find,str) or not find or not isinstance(replacement,str) or len(find)>5000 or len(replacement)>5000):
        raise ValueError('Enter valid literal text to find and replace')
    changed=[];skipped=[]
    for row in rows:
        i=row['id'];status=row['status']
        try:
            if action in ('schedule','clear_schedule'): schedule(db,row,target,date)
            elif action=='verify':
                if row['verified']: raise ValueError('Already verified')
                verify_contact(db,i,row['email'],row['domain'])
            elif action=='retry': retry(db,i)
            elif action=='notes': update_notes(db,i,'\n'.join(filter(None,(row['notes'],notes))))
            elif action=='replace': replace_drafts(db,row,field,find,replacement)
            else:
                allowed={'reject':('REVIEW','NEW','CONTACT_REVIEW','RESEARCH_REVIEW'),
                         'interested':('ACTIVE','COMPLETE','REPLIED','INTERESTED','SEND_REVIEW'),
                         'not_interested':('ACTIVE','COMPLETE','REPLIED','INTERESTED','SEND_REVIEW'),
                         'replied':('ACTIVE','COMPLETE','REPLIED','INTERESTED','SEND_REVIEW','APPROVED')}
                if action=='suppress':
                    if status in ('REJECTED','SUPPRESSED','BOUNCED','NOT_INTERESTED'): raise ValueError('Already stopped')
                elif status not in allowed[action]: raise ValueError('Action unavailable for current status')
                manual_stop(db,i,action)
            changed.append(i)
        except ValueError as exc: skipped.append({'id':i,'company':row['company'],'reason':str(exc)})
    return {'message':f'{len(changed)} updated; {len(skipped)} skipped','changed':changed,'skipped':skipped}
