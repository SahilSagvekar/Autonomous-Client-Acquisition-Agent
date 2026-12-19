import base64, io, json, tempfile, unittest, zipfile
from pathlib import Path
from unittest.mock import patch
from acquisition import campaigns, telegram
from acquisition.config import Config
from acquisition.db import connect, add_lead, tx, now
from acquisition.imports import import_contacts
from acquisition.pipeline import edit_draft, campaign_snapshot
from acquisition.mail import dispatch

def encoded(data):return base64.b64encode(data).decode()

class CampaignTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=connect(self.tmp.name+'/v2.db')
        self.c=Config(brave_key='mock',ai_key='mock',ai_model='mock',max_followups=1,approval_batch=25,
                      ai_input_inr=10,ai_output_inr=20,research_inr=0.1)
        self.cid=campaigns.campaign_create(self.db,{'name':'Logistics','offer':'Document automation','objective':'Book a call','instructions':'Keep concise'})
        self.evidence=[{'url':'https://acmefreight.co/services','title':'Services','text':'We provide international freight forwarding and customs clearance.','retrieved_at':now()}]
        self.response={'choices':[{'message':{'content':json.dumps({'subject':'Customs paperwork','body':'I noticed you provide customs clearance. Could document automation be relevant?','followups':['Would a short conversation be useful?'],'evidence_index':0,'evidence_quote':'international freight forwarding and customs clearance','fit':85,'risk_flags':[]})}}],'usage':{'prompt_tokens':100,'completion_tokens':50}}
    def tearDown(self):self.db.close();self.tmp.cleanup()
    def contact(self,n=1,verified=True):
        return add_lead(self.db,{'company':'Freight '+str(n),'domain':f'freight{n}.co','email':f'ops@freight{n}.co','verified':verified,'campaign_id':self.cid})
    def prep(self):
        with patch('acquisition.campaigns.research',return_value=self.evidence),patch('acquisition.campaigns.generate',return_value=self.response):
            return campaigns.prepare_campaigns(self.db,self.c)
    def test_large_import_and_duplicates(self):
        raw=('email,verified\n'+'\n'.join(f'ops@business{i}.co,TRUE' for i in range(1501))+'\nhello@gmail.com,TRUE\n').encode()
        r=import_contacts(self.db,self.cid,'contacts.csv',encoded(raw))
        self.assertEqual(r['added'],1501);self.assertEqual(r['invalid'],1)
        self.assertEqual(import_contacts(self.db,self.cid,'contacts.csv',encoded(raw))['skipped'],1501)
        data=campaign_snapshot(self.db,self.cid,31,'','ALL')
        self.assertEqual(data['pages'],31);self.assertEqual(len(data['leads']),1)
    def test_xlsx_template_and_row(self):
        path=Path(__file__).resolve().parents[1]/'web/lead-import-template.xlsx'
        self.assertEqual(import_contacts(self.db,self.cid,'template.xlsx',encoded(path.read_bytes()))['added'],0)
        # Insert a synthetic data row into the exported workbook for an end-to-end reader fixture.
        with zipfile.ZipFile(path) as z:
            out=io.BytesIO()
            with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as dest:
                for name in z.namelist():
                    data=z.read(name)
                    if name=='xl/worksheets/sheet1.xml':
                        row=b'<x:row r="2"><x:c r="A2" t="inlineStr"><x:is><x:t>ops@freightdemo.co</x:t></x:is></x:c><x:c r="F2" t="b"><x:v>1</x:v></x:c></x:row>'
                        data=data.replace(b'</x:sheetData>',row+b'</x:sheetData>')
                    dest.writestr(name,data)
            result=import_contacts(self.db,self.cid,'filled.xlsx',encoded(out.getvalue()))
            self.assertEqual(result['added'],1)
            self.assertEqual(result['needs_verification'],0)
    def test_quota_keeps_queued_and_research_cached(self):
        lead=self.contact();self.c.ai_limit=0
        self.assertEqual(self.prep(),0)
        row=self.db.execute('SELECT * FROM leads WHERE id=?',(lead,)).fetchone()
        self.assertEqual(row['status'],'NEW');self.assertEqual(row['research_state'],'cached')
        self.c.ai_limit=1;self.c.research_limit=0
        self.assertEqual(self.prep(),1)
        usage=campaign_snapshot(self.db,self.cid,1,'','ALL')['usage']
        self.assertEqual(usage['requests'],2);self.assertEqual(usage['input_tokens'],100)
        self.assertAlmostEqual(usage['estimated_inr'],0.102)
    def test_empty_evidence_and_unverified(self):
        a=self.contact();b=self.contact(2,False)
        with patch('acquisition.campaigns.research',return_value=[]):self.assertEqual(campaigns.prepare_campaigns(self.db,self.c),0)
        self.assertEqual(self.db.execute('SELECT status FROM leads WHERE id=?',(a,)).fetchone()[0],'RESEARCH_REVIEW')
        self.assertEqual(self.db.execute('SELECT status FROM leads WHERE id=?',(b,)).fetchone()[0],'NEW')
        self.assertEqual(self.db.execute('SELECT count(*) FROM messages').fetchone()[0],0)
    def test_batch_stale_and_replay(self):
        a=self.contact();b=self.contact(2)
        self.assertEqual(self.prep(),2)
        batch=campaigns.preview(self.db,self.c,self.cid)
        self.assertEqual(batch['count'],2)
        self.assertEqual(campaigns.preview(self.db,self.c,self.cid)['token'],batch['token'])
        edit_draft(self.db,a,0,'Edited','Manual edit')
        with self.assertRaises(ValueError):campaigns.approve_batch(self.db,batch['token'])
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages WHERE status='QUEUED'").fetchone()[0],0)
        batch=campaigns.preview(self.db,self.c,self.cid)
        self.assertEqual(batch['count'],1)
        self.assertEqual(campaigns.approve_batch(self.db,batch['token']),1)
        with self.assertRaises(ValueError):campaigns.approve_batch(self.db,batch['token'])
    def test_pause_and_schedule(self):
        self.contact();campaigns.campaign_status(self.db,self.cid,'PAUSED')
        self.assertEqual(self.prep(),0)
        campaigns.campaign_status(self.db,self.cid,'ACTIVE');self.assertEqual(self.prep(),1)
        b=campaigns.preview(self.db,self.c,self.cid);campaigns.approve_batch(self.db,b['token'])
        c=Config(live_send=True,sender_email='sender@business.co',brand='Business',postal_address='Business address',smtp_host='smtp',smtp_user='x',smtp_password='x',imap_host='imap',imap_user='x',imap_password='x')
        campaigns.campaign_status(self.db,self.cid,'PAUSED')
        fail=lambda *args:self.fail('Paused campaign must not send')
        self.assertEqual(dispatch(self.db,c,send=fail,poll=lambda *a:0)['sent'],0)
        campaigns.campaign_status(self.db,self.cid,'ACTIVE')
        with tx(self.db):self.db.execute("UPDATE campaigns SET scheduled_at='2099-01-01T00:00:00+00:00' WHERE id=?",(self.cid,))
        self.assertEqual(dispatch(self.db,c,send=fail,poll=lambda *a:0)['sent'],0)
    def test_telegram_authorized_private_only(self):
        self.c.telegram_chat='12345';self.contact();self.prep()
        batch=campaigns.preview(self.db,self.c,self.cid)
        update={'callback_query':{'id':'abc','data':'approve:'+batch['token'],'from':{'id':999},'message':{'chat':{'id':12345,'type':'private'}}}}
        with patch('acquisition.telegram.call') as call:
            telegram.handle(self.db,self.c,update);call.assert_not_called()
            update['callback_query']['from']['id']=12345;telegram.handle(self.db,self.c,update)
        self.assertEqual(self.db.execute('SELECT status FROM approval_batches WHERE token=?',(batch['token'],)).fetchone()[0],'APPROVED')
    def test_invalid_evidence_quote_not_approved(self):
        obj=json.loads(self.response['choices'][0]['message']['content']);obj['evidence_quote']='Made up claim';self.response['choices'][0]['message']['content']=json.dumps(obj)
        self.contact();self.assertEqual(self.prep(),0)
        with self.assertRaises(ValueError):campaigns.preview(self.db,self.c,self.cid)

class WritingQualityTests(CampaignTests):
    def reply(self,**changes):
        obj=json.loads(self.response['choices'][0]['message']['content']);obj.update(changes)
        return {'choices':[{'message':{'content':json.dumps(obj)}}],'usage':{'prompt_tokens':100,'completion_tokens':50}}
    def test_banned_phrase_retried_once_then_needs_review(self):
        lead=self.contact();bad=self.reply(body='I hope this email finds you well. I noticed you provide customs clearance.')
        with patch('acquisition.campaigns.research',return_value=self.evidence),patch('acquisition.campaigns.generate',return_value=bad) as model:
            self.assertEqual(campaigns.prepare_campaigns(self.db,self.c),1)
            self.assertEqual(model.call_count,2)
            self.assertIn('finds you well',model.call_args_list[1].args[4])
        row=self.db.execute('SELECT * FROM leads WHERE id=?',(lead,)).fetchone()
        self.assertEqual(row['batch_eligible'],0);self.assertIn('quality',row['reason'])
    def test_retry_fixes_draft(self):
        lead=self.contact();bad=self.reply(specificity=1);good=self.reply(specificity=5)
        with patch('acquisition.campaigns.research',return_value=self.evidence),patch('acquisition.campaigns.generate',side_effect=[bad,good]):
            self.assertEqual(campaigns.prepare_campaigns(self.db,self.c),1)
        row=self.db.execute('SELECT * FROM leads WHERE id=?',(lead,)).fetchone()
        self.assertEqual(row['batch_eligible'],1);self.assertNotIn('quality',row['reason'])
    def test_no_retry_without_quota(self):
        self.contact();self.c.ai_limit=1
        with patch('acquisition.campaigns.research',return_value=self.evidence),patch('acquisition.campaigns.generate',return_value=self.reply(specificity=1)) as model:
            self.assertEqual(campaigns.prepare_campaigns(self.db,self.c),1);self.assertEqual(model.call_count,1)
    def test_quote_match_ignores_case_and_spacing(self):
        self.contact()
        with patch('acquisition.campaigns.research',return_value=self.evidence),patch('acquisition.campaigns.generate',return_value=self.reply(evidence_quote='International  freight forwarding')):
            self.assertEqual(campaigns.prepare_campaigns(self.db,self.c),1)
    def test_style_saved_and_reopen_db(self):
        campaigns.campaign_style(self.db,self.cid,'Casual','Hi Sam, saw your Dubai route...')
        self.db.close();self.db=connect(self.tmp.name+'/v2.db')
        row=self.db.execute('SELECT instructions,examples FROM campaigns WHERE id=?',(self.cid,)).fetchone()
        self.assertEqual(tuple(row),('Casual','Hi Sam, saw your Dubai route...'))
        with self.assertRaises(ValueError):campaigns.campaign_style(self.db,1,'x','y')
