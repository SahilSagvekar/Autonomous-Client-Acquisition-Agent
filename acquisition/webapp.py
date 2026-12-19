from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
from contextlib import closing
import json, base64, hmac, secrets, threading
from .db import connect,setting
from .pipeline import *
from .campaigns import prepare_campaigns
from .worker import cycle,exclusive,run_forever
from .mail import configuration_error
from .campaigns import campaign_create,campaign_style,campaign_status,list_campaigns,preview,approve_batch,retry,batch_details,update_notes
from .imports import import_contacts
from .bulk import selection_ids,bulk_apply,campaign_schedule
from .campaigns import preview_selected

ROOT=Path(__file__).resolve().parent.parent/'web'
def make_handler(c):
    csrf=secrets.token_urlsafe(32)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,fmt,*args):
            # Never log query strings, request data, passwords or authorization headers.
            pass
        def respond(self,status,data,content_type='application/json',extra=None):
            raw=json.dumps(data,ensure_ascii=False).encode() if content_type=='application/json' else data
            self.send_response(status)
            self.send_header('Content-Type',content_type)
            self.send_header('Content-Length',str(len(raw)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('X-Frame-Options','DENY')
            self.send_header('Referrer-Policy','no-referrer')
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
            for key,val in (extra or {}).items(): self.send_header(key,val)
            self.end_headers();self.wfile.write(raw)
        def authenticated(self):
            if not c.admin_password:
                return self.client_address[0] in ('127.0.0.1','::1')
            expected='Basic '+base64.b64encode(('admin:'+c.admin_password).encode()).decode()
            if hmac.compare_digest(self.headers.get('Authorization',''),expected): return True
            self.respond(401,{'error':'Authentication required'},extra={'WWW-Authenticate':'Basic realm="Acquisition dashboard"'})
            return False
        def do_GET(self):
            if not self.authenticated(): return
            path=urlsplit(self.path).path
            if path=='/api/state':
                with closing(connect(c.db)) as db:
                    q=parse_qs(urlsplit(self.path).query)
                    campaigns=list_campaigns(db)
                    try:
                        cid=int(q.get('campaign_id',[campaigns[0]['id']])[0]);page=max(1,int(q.get('page',['1'])[0]))
                    except ValueError:
                        self.respond(400,{'error':'Invalid campaign or page'});return
                    campaign=next((ca for ca in campaigns if ca['id']==cid),None)
                    if not campaign:
                        self.respond(404,{'error':'Campaign not found'});return
                    result=campaign_snapshot(db,cid,page,q.get('q',[''])[0],q.get('status',['ALL'])[0])
                    result.update(campaigns=campaigns,campaign=campaign)
                    pending=db.execute("SELECT token FROM approval_batches WHERE campaign_id=? AND status='PENDING' AND kind='eligible' LIMIT 1",(cid,)).fetchone()
                    result['pending_batch']=pending['token'] if pending else None
                    result.update({'csrf':csrf,'config':{'live':c.live_send,'send_note':configuration_error(c),'brand':c.brand,'offer':c.offer,
                        'discovery_enabled':c.enable_discovery,'apollo_connected':bool(c.apollo_key),'research_mode':c.research_mode,'resolved_research_mode':c.resolved_research_mode(),'research_connected':c.resolved_research_mode()!='brave' or bool(c.brave_key),
                        'ai_connected':bool(c.ai_key and c.ai_model),'daily_limit':c.daily_send_limit,'timezone':c.timezone,
                        'research_limit':c.research_limit,'ai_limit':c.ai_limit,'telegram_connected':bool(c.telegram_token and c.telegram_chat),'last_cycle':setting(db,'last_cycle'),'last_inbox_sync':setting(db,'last_inbox_sync')}})
                    self.respond(200,result)
            elif path=='/api/selection':
                try:
                    q=parse_qs(urlsplit(self.path).query)
                    with closing(connect(c.db)) as db:
                        self.respond(200,{'ids':selection_ids(db,int(q.get('campaign_id',['0'])[0]),q.get('q',[''])[0],q.get('status',['ALL'])[0])})
                except ValueError as e: self.respond(400,{'error':str(e)})
            elif path=='/api/batch':
                try:
                    with closing(connect(c.db)) as db:
                        self.respond(200,batch_details(db,parse_qs(urlsplit(self.path).query).get('token',[''])[0]))
                except ValueError as e: self.respond(400,{'error':str(e)})
            elif path=='/lead-import-template.xlsx':
                self.respond(200,(ROOT/'lead-import-template.xlsx').read_bytes(),
                    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    {'Content-Disposition':'attachment; filename="Lead-Import-Template.xlsx"'})
            elif path in ('/','/app.js','/style.css'):
                filename,ctype={'/':('index.html','text/html; charset=utf-8'),'/app.js':('app.js','text/javascript; charset=utf-8'),'/style.css':('style.css','text/css; charset=utf-8')}[path]
                self.respond(200,(ROOT/filename).read_bytes(),ctype)
            else: self.respond(404,{'error':'Not found'})
        def do_POST(self):
            if not self.authenticated(): return
            if not hmac.compare_digest(self.headers.get('X-CSRF-Token',''),csrf):
                self.respond(403,{'error':'Invalid request token'});return
            if self.headers.get('Content-Type','').split(';')[0]!='application/json':
                self.respond(415,{'error':'JSON required'});return
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=28_000_000: raise ValueError('Invalid or oversized request')
                data=json.loads(self.rfile.read(size))
                if not isinstance(data,dict): raise ValueError('JSON object required')
                path=urlsplit(self.path).path
                if path=='/api/run':
                    # Keep long-running provider requests off the HTTP request thread.
                    def background():
                        try: cycle(c)
                        except Exception as exc:
                            print('Manual cycle:',type(exc).__name__,flush=True)
                    threading.Thread(target=background,daemon=True).start()
                    self.respond(202,{'message':'Cycle requested; check activity'});return
                with exclusive(c),closing(connect(c.db)) as db:
                    if path=='/api/import':
                        result=import_contacts(db,int(data['campaign_id']),str(data['filename']),data['file']) if 'file' in data else import_csv(db,str(data.get('csv','')))
                    elif path=='/api/campaign': result={'id':campaign_create(db,data),'message':'Campaign created'}
                    elif path=='/api/campaign/style':
                        campaign_style(db,int(data['id']),data.get('instructions',''),data.get('examples',''));result={'message':'Writing style saved; applies to new drafts'}
                    elif path=='/api/campaign/status':
                        campaign_status(db,int(data['id']),data['status']);result={'message':'Campaign '+data['status'].lower()}
                    elif path=='/api/campaign/schedule':
                        if data.get('confirm') is not True: raise ValueError('Confirmation required')
                        campaign_schedule(db,int(data['campaign_id']),data.get('scheduled_at'),data.get('clear') is True)
                        result={'message':'Campaign timing updated'}
                    elif path=='/api/bulk': result=bulk_apply(db,int(data['campaign_id']),data['ids'],data)
                    elif path=='/api/bulk/preview': result=preview_selected(db,int(data['campaign_id']),data['ids'])
                    elif path=='/api/bulk/approve':
                        if data.get('confirm') is not True: raise ValueError('Explicit approval required')
                        result={'message':f"{approve_batch(db,data['token'],'manual',data.get('reviewed_ids'),int(data['campaign_id']))} sequences approved"}
                    elif path=='/api/batch/preview': result=preview(db,c,int(data['campaign_id']))
                    elif path=='/api/batch/approve':
                        if data.get('confirm') is not True: raise ValueError('Explicit batch approval required')
                        result={'message':f"{approve_batch(db,data['token'])} sequences approved"}
                    elif path=='/api/notes':
                        update_notes(db,int(data['id']),data['notes']);result={'message':'Notes saved; research queued again'}
                    elif path=='/api/retry':
                        retry(db,int(data['id']));result={'message':'Research queued again'}
                    elif path=='/api/prepare': result={'prepared':prepare_campaigns(db,c)+prepare(db,c)}
                    elif path=='/api/verify':
                        verify_contact(db,int(data['id']),data['email'],data['domain']); result={'message':'Business address confirmed'}
                    elif path=='/api/edit':
                        edit_draft(db,int(data['id']),int(data['step']),data['subject'],data['body']);result={'message':'Draft saved'}
                    elif path=='/api/approve':
                        if data.get('confirm') is not True: raise ValueError('Explicit sequence approval required')
                        approve(db,int(data['id']));result={'message':'Sequence approved'}
                    elif path=='/api/stop':
                        manual_stop(db,int(data['id']),data['action']);result={'message':'Sequence stopped'}
                    else: self.respond(404,{'error':'Unknown action'});return
                self.respond(200,result)
            except (ValueError,KeyError,TypeError) as exc:
                self.respond(400,{'error':str(exc)})
            except RuntimeError as exc:
                self.respond(409,{'error':str(exc)})
            except Exception:
                self.respond(500,{'error':'Operation failed; check worker logs'})
    return Handler

def serve(c,worker=True):
    if c.host not in ('127.0.0.1','localhost','::1') and len(c.admin_password)<12:
        raise ValueError('For non-loopback binding set ADMIN_PASSWORD to at least 12 characters')
    server=ThreadingHTTPServer((c.host,c.port),make_handler(c))
    stop_event=threading.Event()
    if worker: threading.Thread(target=run_forever,args=(c,stop_event),daemon=True).start()
    print(f'Dashboard: http://{c.host}:{c.port} (worker {"enabled" if worker else "disabled"})',flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: stop_event.set();server.server_close()
