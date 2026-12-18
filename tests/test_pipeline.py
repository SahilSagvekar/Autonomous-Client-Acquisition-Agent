import tempfile, unittest, json, email
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch
from datetime import datetime, timezone, timedelta
from acquisition.config import Config
from acquisition.db import *
from acquisition.pipeline import *
from acquisition.mail import *
from acquisition.providers import discover, research
from acquisition.worker import cycle

class Cases(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.c=Config(db=str(Path(self.temp.name)/'db.sqlite3'),
            sender_email='sales@mybusiness.net',brand='Independent business',postal_address='Business correspondence address',
            live_send=True,smtp_host='smtp.invalid',smtp_user='sales',smtp_password='xyz',imap_host='imap.invalid',imap_user='sales',imap_password='xyz')
        self.db=connect(self.c.db)
    def tearDown(self):
        self.db.close(); self.temp.cleanup()
    def lead(self,company='Acme Freight',addr='alex@acme-freight.net',domain='acme-freight.net',verified=True):
        return add_lead(self.db,dict(company=company,domain=domain,email=addr,verified=verified,name='Alex Doe',title='Founder'))
    def approve_one(self):
        lid=self.lead();self.assertEqual(prepare(self.db,self.c),1);approve(self.db,lid);return lid
    def sent(self):
        return dispatch(self.db,self.c,send=lambda *args:None,poll=lambda *args:0)
    def test_import_duplicates_and_unverified(self):
        csv='company,domain,name,email,verified\nAcme,acme-freight.net,Alex,alex@acme-freight.net,true\nAcme,acme-freight.net,Alex,alex@acme-freight.net,true\nOther,other-freight.net,Ana,ana@personal.net,true'
        self.assertEqual(import_csv(self.db,csv),{'added':2,'skipped':1,'invalid':0})
        self.assertEqual(prepare(self.db,self.c),1)
        self.assertEqual(summary(self.db)['REVIEW'],1)
    def test_verified_work_address_required(self):
        lid=self.lead(verified=False); self.assertEqual(prepare(self.db,self.c),0)
        with self.assertRaises(ValueError): verify_contact(self.db,lid,'x@gmail.com','acme-freight.net')
        verify_contact(self.db,lid,'alex@acme-freight.net','acme-freight.net');self.assertEqual(prepare(self.db,self.c),1)
    def test_unapproved_draft_never_sent(self):
        self.lead();prepare(self.db,self.c);self.assertEqual(self.sent()['sent'],0)
    def test_dry_run_does_not_send_or_poll(self):
        self.approve_one();self.c.live_send=False
        def die(*_):self.fail('Dry run called provider')
        self.assertEqual(dispatch(self.db,self.c,send=die,poll=die)['sent'],0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages WHERE status='QUEUED'").fetchone()[0],1)
    def test_approve_then_followup(self):
        lid=self.approve_one();self.assertEqual(self.sent()['sent'],1)
        rows=self.db.execute('SELECT * FROM messages ORDER BY step').fetchall()
        self.assertEqual([r['status'] for r in rows],['SENT','QUEUED','WAITING'])
        self.assertGreater(datetime.fromisoformat(rows[1]['due_at']),datetime.now(timezone.utc)+timedelta(days=2))
        self.assertEqual(self.sent()['sent'],0)
        with tx(self.db):
            set_setting(self.db,'last_send_attempt','2000-01-01T00:00:00+00:00')
            self.db.execute("UPDATE messages SET due_at=? WHERE step=1",(now(),))
        self.assertEqual(self.sent()['sent'],1)
        self.assertEqual(self.db.execute("SELECT status FROM messages WHERE step=2").fetchone()[0],'QUEUED')
    def test_quote_unsubscribe_not_counted_as_optout(self):
        msg=EmailMessage();msg['From']='alex@acme-freight.net';msg.set_content("Thanks!\n> Reply unsubscribe.")
        self.assertEqual(classify(msg),('REPLIED',False))
    def test_reply_stops_all_future_messages(self):
        lid=self.approve_one();self.sent()
        msg=EmailMessage();msg['From']='alex@acme-freight.net';msg.set_content('Yes interested, let us schedule a call')
        with tx(self.db):self.assertEqual(record_inbound(self.db,msg),1)
        self.assertEqual(self.db.execute('SELECT status FROM leads WHERE id=?',(lid,)).fetchone()[0],'INTERESTED')
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages WHERE status IN ('QUEUED','WAITING')").fetchone()[0],0)
    def test_optout_persistent(self):
        lid=self.approve_one();self.sent();msg=EmailMessage();msg['From']='alex@acme-freight.net';msg.set_content('Please unsubscribe me')
        with tx(self.db):record_inbound(self.db,msg)
        self.assertIsNotNone(self.db.execute('SELECT * FROM suppression').fetchone());self.assertIsNone(self.lead())
    def test_daily_cap_counted_across_runs(self):
        self.c.daily_send_limit=1;self.approve_one();self.sent()
        other=self.lead('Other','b@other-freight.net','other-freight.net');prepare(self.db,self.c);approve(self.db,other)
        with tx(self.db): set_setting(self.db,'last_send_attempt','2000-01-01T00:00:00+00:00')
        self.assertEqual(self.sent()['note'],'Daily send limit reached')
    def test_send_failure_not_retried(self):
        lid=self.approve_one()
        def failure(*args):raise OSError('network')
        self.assertEqual(dispatch(self.db,self.c,send=failure,poll=lambda *args:0)['sent'],0)
        self.assertEqual(self.db.execute('SELECT status FROM leads WHERE id=?',(lid,)).fetchone()[0],'SEND_REVIEW')
        self.assertEqual(self.db.execute("SELECT status FROM messages WHERE step=0").fetchone()[0],'UNCERTAIN')
        self.assertEqual(self.sent()['sent'],0)
    def test_recovery_abandoned_sending(self):
        self.approve_one()
        with tx(self.db):self.db.execute("UPDATE messages SET status='SENDING' WHERE step=0")
        recover_uncertain(self.db)
        self.assertEqual(self.db.execute('SELECT status FROM leads').fetchone()[0],'SEND_REVIEW')
    def test_mail_poll_failure_blocks_send(self):
        self.approve_one()
        def fail(*args):raise OSError('mailbox unavailable')
        with self.assertRaises(OSError):dispatch(self.db,self.c,send=lambda *args:self.fail('Unsafe send'),poll=fail)
        self.assertEqual(self.db.execute("SELECT status FROM messages WHERE step=0").fetchone()[0],'QUEUED')
    def test_duplicate_company_approval(self):
        self.approve_one();lid=self.lead(addr='sam@acme-freight.net');prepare(self.db,self.c)
        with self.assertRaises(ValueError):approve(self.db,lid)
    def test_evidence_grounding_and_review(self):
        self.c.brave_key='fake';self.c.ai_key='fake';self.c.ai_model='fake';lid=self.lead()
        with patch('acquisition.pipeline.research',return_value=[{'url':'https://acme-freight.net/services','title':'Services','text':'International freight','retrieved_at':now()}]),patch('acquisition.pipeline.ai_personalize',return_value={'opening':'Your website describes international freight.','opportunity':'Could document automation fit?','evidence_index':0,'fit':85}):
            prepare(self.db,self.c)
        self.assertEqual(snapshot(self.db)['leads'][0]['score'],85)
        self.assertIn('international freight',snapshot(self.db)['leads'][0]['messages'][0]['body'])
        self.assertEqual(self.sent()['sent'],0)
    def test_provider_discovery_enrichment_budget(self):
        self.c.enable_discovery=True;self.c.enable_enrichment=True;self.c.apollo_key='fake';self.c.enrichment_limit=1
        with patch('acquisition.providers.apollo_search',return_value=[{'id':'1','first_name':'Alex','organization':{'name':'Acme','primary_domain':'acme-freight.net'}},{'id':'2','first_name':'Other','organization':{'name':'Other','primary_domain':'other-freight.net'}}]),patch('acquisition.providers.apollo_enrich',return_value={'name':'Alex Doe','email':'alex@acme-freight.net','email_status':'verified'}) as enrich:
            discover(self.db,self.c);discover(self.db,self.c);self.assertEqual(enrich.call_count,1)
        self.assertEqual(summary(self.db)['TOTAL'],2)
        self.assertEqual(prepare(self.db,self.c),1)
    def test_reserved_demo_domain_blocked(self):
        lid=self.lead(domain='demo.invalid',addr='a@demo.invalid');prepare(self.db,self.c);approve(self.db,lid)
        self.assertEqual(dispatch(self.db,self.c,send=lambda *args:self.fail('Demo delivery'),poll=lambda *args:0)['sent'],0)
    def test_cycle_without_credentials(self):
        c=Config(db=self.c.db)
        result=cycle(c,force_discovery=True)
        self.assertEqual(result['discovery']['discovered'],0)
    def test_no_duplicate_initial_message_after_approval(self):
        lid=self.approve_one()
        with self.assertRaises(ValueError):approve(self.db,lid)
        self.sent()
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages WHERE step=0 AND status='SENT'").fetchone()[0],1)

if __name__=='__main__':unittest.main()
