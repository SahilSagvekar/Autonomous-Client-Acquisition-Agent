import sqlite3, tempfile, unittest, json, threading, urllib.request
from datetime import datetime, timezone, timedelta
from http.server import ThreadingHTTPServer
from contextlib import closing
from acquisition.db import connect, add_lead, tx, now, set_setting, SCHEMA
from acquisition.config import Config
from acquisition.bulk import bulk_apply, selection_ids, campaign_schedule
from acquisition.campaigns import campaign_create, campaign_status, preview_selected, approve_batch, preview
from acquisition.pipeline import approve, campaign_snapshot
from acquisition.mail import dispatch
from acquisition.webapp import make_handler

class BulkTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=self.tmp.name+'/state.db'
        self.db=connect(self.path)
        self.c=Config(db=self.path,live_send=True,sender_email='sender@business.co',brand='Business',postal_address='Business address',smtp_host='smtp',smtp_user='x',smtp_password='x',imap_host='imap',imap_user='x',imap_password='x')
        self.cid=campaign_create(self.db,dict(name='Freight',offer='Document workflows',objective='Conversation'))
        self.future=(datetime.now(timezone.utc)+timedelta(days=2)).isoformat(timespec='seconds')
    def tearDown(self): self.db.close();self.tmp.cleanup()
    def lead(self,n=1,verified=True,cid=None,domain=None):
        return add_lead(self.db,dict(company=f'Company {n}',domain=domain or f'company{n}.co',email=f'ops{n}@{domain or f"company{n}.co"}',verified=verified,campaign_id=cid or self.cid))
    def draft(self,i,eligible=1):
        with tx(self.db):
            self.db.execute("UPDATE leads SET status='REVIEW',batch_eligible=? WHERE id=?",(eligible,i))
            for step in range(3):
                self.db.execute('INSERT INTO messages(lead_id,step,subject,body) VALUES(?,?,?,?)',(i,step,'Document workflows','Hi, can we discuss document workflows?'))
    def bulk(self,ids,action,**kw):
        return bulk_apply(self.db,self.cid,ids,dict(action=action,confirm=True,**kw))
    def message(self,i,step=0):
        return self.db.execute('SELECT * FROM messages WHERE lead_id=? AND step=?',(i,step)).fetchone()
    def send(self):
        return dispatch(self.db,self.c,send=lambda *args:None,poll=lambda *args:0)['sent']
    def test_schedule_before_draft_persists_and_requires_approval(self):
        i=self.lead();self.assertEqual(self.bulk([i],'schedule',target='first',scheduled_at=self.future)['changed'],[i])
        self.draft(i);self.assertEqual(self.send(),0)
        approve(self.db,i);self.assertEqual(self.send(),0)
        self.assertEqual(selection_ids(self.db,self.cid,'','SCHEDULED'),[i])
        self.assertEqual(self.bulk([i],'clear_schedule',target='first')['changed'],[i]);self.assertEqual(self.send(),1)
        self.assertEqual(self.bulk([i],'schedule',target='first',scheduled_at=self.future)['changed'],[])
    def test_followup_override_preserves_waiting_and_default(self):
        i=self.lead();self.draft(i);approve(self.db,i)
        self.bulk([i],'schedule',target='followup1',scheduled_at=self.future)
        self.assertEqual(self.message(i,1)['status'],'WAITING')
        self.assertEqual(self.send(),1)
        self.assertEqual(self.message(i,1)['scheduled_at'],self.future)
        original=self.message(i,1)['due_at']
        self.bulk([i],'clear_schedule',target='next')
        self.assertEqual(self.message(i,1)['due_at'],original)
        self.assertEqual(self.message(i,1)['scheduled_at'],'')
        self.assertEqual(self.send(),0)
    def test_schedule_due_and_campaign_gate(self):
        i=self.lead();self.draft(i);approve(self.db,i)
        self.bulk([i],'schedule',target='first',scheduled_at=self.future)
        past='2000-01-01T00:00:00+00:00'
        with tx(self.db): self.db.execute('UPDATE messages SET scheduled_at=? WHERE lead_id=? AND step=0',(past,i))
        campaign_schedule(self.db,self.cid,self.future)
        self.assertEqual(self.send(),0)
        campaign_schedule(self.db,self.cid,'',True)
        campaign_status(self.db,self.cid,'PAUSED');self.assertEqual(self.send(),0)
        campaign_status(self.db,self.cid,'ACTIVE');self.assertEqual(self.send(),1)
    def test_bulk_scope_exact_and_unverified_filter(self):
        a=self.lead(1,False);b=self.lead(2,False);other=self.lead(3,False,cid=1)
        self.assertEqual(set(selection_ids(self.db,self.cid,'','UNVERIFIED')),{a,b})
        with self.assertRaises(ValueError): self.bulk([a,other],'verify')
        with self.assertRaises(ValueError): self.bulk([a,a],'verify')
        with self.assertRaises(ValueError): bulk_apply(self.db,self.cid,[a],{'action':'verify'})
        self.assertEqual(self.bulk([a,b],'verify')['changed'],[a,b])
        self.assertEqual(selection_ids(self.db,self.cid,'','UNVERIFIED'),[])
        self.assertEqual(self.bulk([a,b],'verify')['changed'],[])
    def test_filter_across_pages(self):
        ids=[self.lead(n) for n in range(1,61)]
        self.assertEqual(len(campaign_snapshot(self.db,self.cid,1,'','ALL')['leads']),50)
        self.assertEqual(selection_ids(self.db,self.cid,'','ALL'),list(reversed(ids)))
        self.assertEqual(selection_ids(self.db,self.cid,'Company 60','ALL'),[ids[-1]])
    def test_notes_retry_and_replace(self):
        a=self.lead(1);b=self.lead(2);self.draft(b)
        self.assertEqual(self.bulk([a,b],'notes',notes='Context')['changed'],[a])
        self.bulk([a],'notes',notes='More')
        self.assertEqual(self.db.execute('SELECT notes FROM leads WHERE id=?',(a,)).fetchone()[0],'Context\nMore')
        self.assertEqual(self.bulk([a,b],'replace',field='body',find='document workflows',replacement='invoice workflows')['changed'],[b])
        self.assertIn('invoice workflows',self.message(b)['body'])
        self.assertEqual(self.db.execute('SELECT batch_eligible FROM leads WHERE id=?',(b,)).fetchone()[0],0)
        with tx(self.db):self.db.execute("UPDATE leads SET status='RESEARCH_REVIEW' WHERE id=?",(a,))
        self.assertEqual(self.bulk([a,b],'retry')['changed'],[a])
    def test_manual_approval_and_token_isolation(self):
        a=self.lead(1);b=self.lead(2);d=self.lead(3,False)
        self.draft(a,0);self.draft(b)
        standard=preview(self.db,self.c,self.cid)
        manual=preview_selected(self.db,self.cid,[a,b,d])
        self.assertEqual(manual['count'],2);self.assertEqual(manual['skipped'][0]['id'],d)
        with self.assertRaises(ValueError): approve_batch(self.db,manual['token'])
        with self.assertRaises(ValueError): approve_batch(self.db,manual['token'],'manual',[a],self.cid)
        with self.assertRaises(ValueError): approve_batch(self.db,standard['token'],'manual',[b],self.cid)
        self.bulk([a],'schedule',scheduled_at=self.future)
        with self.assertRaises(ValueError): approve_batch(self.db,manual['token'],'manual',[a,b],self.cid)
        self.assertEqual(self.message(a)['status'],'DRAFT')
        manual=preview_selected(self.db,self.cid,[a,b])
        campaign_status(self.db,self.cid,'PAUSED')
        with self.assertRaises(ValueError): approve_batch(self.db,manual['token'],'manual',[a,b],self.cid)
        campaign_status(self.db,self.cid,'ACTIVE')
        self.assertEqual(approve_batch(self.db,manual['token'],'manual',[a,b],self.cid),2)
        self.assertEqual(self.message(a)['status'],'QUEUED')
    def test_duplicate_domain_and_suppression(self):
        a=self.lead(1);b=self.lead(2,domain='company1.co');self.draft(a);self.draft(b)
        batch=preview_selected(self.db,self.cid,[a,b])
        self.assertEqual(batch['count'],1)
        self.bulk([a],'suppress')
        with self.assertRaises(ValueError):approve_batch(self.db,batch['token'],'manual',[a],self.cid)
        self.assertEqual(self.message(a)['status'],'CANCELLED')
    def test_invalid_schedule_no_partial_mutation(self):
        a=self.lead()
        for time in ['tomorrow','2000-01-01T00:00:00+00:00','2099-01-01T00:00:00']:
            with self.assertRaises(ValueError):self.bulk([a],'schedule',scheduled_at=time)
        self.assertEqual(self.db.execute('SELECT scheduled_at FROM leads WHERE id=?',(a,)).fetchone()[0],'')
    def test_migrate_v21_db(self):
        path=self.tmp.name+'/old.db'
        with closing(sqlite3.connect(path)) as old:
            old.executescript(SCHEMA)
            old.execute("INSERT INTO leads(company,source,created_at,updated_at) VALUES('Old business','import',?,?)",(now(),now()))
            old.execute("INSERT INTO messages(lead_id,step,subject,body) VALUES(1,0,'Old subject','Old body')")
            old.execute("INSERT INTO approval_batches VALUES('old',1,'PENDING',?)",(now(),))
            old.commit()
        with closing(connect(path)) as db:
            self.assertEqual(db.execute('SELECT company,scheduled_at FROM leads').fetchone()[:],('Old business',''))
            self.assertEqual(db.execute('SELECT subject,scheduled_at FROM messages').fetchone()[:],('Old subject',''))
            self.assertEqual(db.execute('SELECT kind FROM approval_batches').fetchone()[0],'eligible')
    def test_http_selection_and_schedule(self):
        i=self.lead();server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(self.c))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        root=f'http://127.0.0.1:{server.server_port}'
        try:
            with urllib.request.urlopen(root+f'/api/state?campaign_id={self.cid}') as r: state=json.load(r)
            with urllib.request.urlopen(root+f'/api/selection?campaign_id={self.cid}') as r: self.assertEqual(json.load(r)['ids'],[i])
            req=urllib.request.Request(root+'/api/bulk',data=json.dumps(dict(campaign_id=self.cid,ids=[i],action='schedule',scheduled_at=self.future,confirm=True)).encode(),headers={'Content-Type':'application/json','X-CSRF-Token':state['csrf']})
            with urllib.request.urlopen(req) as r: self.assertEqual(json.load(r)['changed'],[i])
        finally: server.shutdown();server.server_close();thread.join()

if __name__=='__main__':unittest.main()
