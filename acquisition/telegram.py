"""Private-chat Telegram approval surface. No webhook or public port required."""
from .db import setting,set_setting,tx,log
from .providers import request_json,ProviderError
from .campaigns import list_campaigns,preview,approve_batch,campaign_status

def call(c,method,body):
    response=request_json('https://api.telegram.org/bot'+c.telegram_token+'/'+method,body=body)
    if not response.get('ok'): raise ProviderError('Telegram request failed')
    return response.get('result')

def authorized(c,chat,user):
    allowed=c.telegram_chat.strip()
    return (allowed.isdecimal() and int(allowed)>0 and chat.get('type')=='private'
            and str(chat.get('id'))==allowed and str(user.get('id'))==allowed)

def send(c,text,keyboard=None):
    body={'chat_id':c.telegram_chat,'text':text[:3900]}
    if keyboard: body['reply_markup']={'inline_keyboard':keyboard}
    return call(c,'sendMessage',body)

def handle(db,c,update):
    msg=update.get('message') or {}
    cb=update.get('callback_query') or {}
    if cb:
        msg=cb.get('message') or {}
        if not authorized(c,msg.get('chat',{}),cb.get('from',{})): return
        data=str(cb.get('data',''))
        try:
            if not data.startswith('approve:'): raise ValueError('Unknown approval')
            count=approve_batch(db,data.split(':',1)[1])
            answer=f'{count} exact sequences approved; sending follows your settings.'
        except ValueError as e: answer=str(e)
        call(c,'answerCallbackQuery',{'callback_query_id':cb['id'],'text':answer[:190]})
        send(c,answer)
        return
    if not authorized(c,msg.get('chat',{}),msg.get('from',{})): return
    parts=str(msg.get('text','')).strip().split()
    if not parts: return
    command=parts[0].split('@')[0]
    try:
        if command in ('/start','/help','/campaigns'):
            lines=['Campaign controls','/review ID — preview exact next batch','/pause ID — stop new sends and prep','/resume ID — resume campaign','Review full sequences in the dashboard before approving.','']
            for ca in list_campaigns(db)[:25]:
                if not ca['legacy']: lines.append(f"{ca['id']}: {ca['name']} | {ca['status']} | {ca['total']} contacts")
            send(c,'\n'.join(lines))
        elif command=='/review' and len(parts)==2:
            result=preview(db,c,int(parts[1]))
            lines=[f"{result['campaign']}: {result['count']} sequences in this exact batch.",
                   'Sample previews (up to 3 initial drafts; full sequences in dashboard):']
            for lead in result['samples'][:3]:
                m=lead['messages'][0];lines.extend(['',lead['company'],m['subject'],m['body'][:600]])
            lines.append('\nApprove only after reviewing the campaign and drafts. All messages in this snapshot, including follow-ups, will be approved. Live send follows configured limits.')
            send(c,'\n'.join(lines),[[{'text':f"Approve {result['count']} sequences",'callback_data':'approve:'+result['token']}]])
        elif command in ('/pause','/resume') and len(parts)==2:
            campaign_status(db,int(parts[1]),'PAUSED' if command=='/pause' else 'ACTIVE')
            send(c,'Campaign '+('paused' if command=='/pause' else 'resumed'))
    except (ValueError,KeyError) as e: send(c,str(e))

def poll(db,c):
    if not c.telegram_token or not c.telegram_chat.isdecimal() or int(c.telegram_chat)<=0: return
    offset=int(setting(db,'telegram_offset','0'))
    result=call(c,'getUpdates',{'offset':offset,'timeout':0,'limit':20,'allowed_updates':['message','callback_query']}) or []
    for update in result:
        uid=int(update['update_id'])
        # Persist acknowledgement before processing; failed or interrupted commands can be retried by operator.
        with tx(db): set_setting(db,'telegram_offset',uid+1)
        handle(db,c,update)
