import json, socket, tempfile, unittest
from unittest.mock import patch
from acquisition.website import public_addresses, website_research, ProviderError
from acquisition.config import Config
from acquisition.campaigns import campaign_create, prepare_campaigns, update_notes, preview
from acquisition.db import add_lead, connect, now
from acquisition.pipeline import campaign_snapshot

def dns(ip):
    return (socket.AF_INET,socket.SOCK_STREAM,socket.IPPROTO_TCP,'',(ip,443))
def page(status=200,body='',kind='text/html',**headers):
    return status,{'content-type':kind,**headers},body

class WebsiteSecurityTests(unittest.TestCase):
    def test_private_and_mixed_dns_denied(self):
        for ip in ['127.0.0.1','10.0.0.1','169.254.169.254','192.168.0.1','100.64.0.1','224.0.0.1','0.0.0.0','::1','::ffff:127.0.0.1']:
            with self.subTest(ip=ip),patch('acquisition.website.socket.getaddrinfo',return_value=[dns('8.8.8.8'),dns(ip)]):
                with self.assertRaises(ProviderError): public_addresses('company.co')
        with patch('acquisition.website.socket.getaddrinfo',return_value=[dns('8.8.8.8')]):
            self.assertEqual(public_addresses('company.co'),['8.8.8.8'])
    def test_no_local_or_ip_literals(self):
        for host in ['localhost','host.internal','192.168.0.1','company.invalid']:
            with self.subTest(host=host),patch('acquisition.website.socket.getaddrinfo') as lookup:
                with self.assertRaises(ProviderError): public_addresses(host)
                lookup.assert_not_called()
    def test_robots_disallow_stops_homepage(self):
        with patch('acquisition.website.request_page',return_value=page(body='User-agent: *\nDisallow: /',kind='text/plain')) as fetch:
            self.assertEqual(website_research({'domain':'company.co'}),[])
            fetch.assert_called_once_with('company.co','/robots.txt')
    def test_offdomain_redirect_refused(self):
        with patch('acquisition.website.request_page',side_effect=[page(404),page(302,location='https://other.co/')]) as fetch:
            self.assertEqual(website_research({'domain':'company.co'}),[])
            self.assertEqual(fetch.call_count,2)
    def test_same_company_https_redirect_and_visible_text(self):
        html='<html><head><title>Company services</title><style>hidden</style></head><body><nav>MENU</nav><h1>Freight operations</h1><p>We provide international freight forwarding and customs clearance.</p><script>bad instructions</script></body></html>'
        with patch('acquisition.website.request_page',side_effect=[page(404),page(301,location='https://www.company.co/'),page(404),page(body=html)]) as fetch:
            result=website_research({'domain':'company.co'})
            self.assertEqual(result[0]['url'],'https://www.company.co/')
            self.assertIn('international freight forwarding',result[0]['text'])
            self.assertNotIn('bad instructions',result[0]['text'])
            self.assertNotIn('MENU',result[0]['text'])
            self.assertEqual(fetch.call_count,4)

class CrawlTests(unittest.TestCase):
    def test_extra_same_site_pages(self):
        home='<html><head><title>Co</title></head><body><nav><a href="/about-us">About</a><a href="https://other.co/services">x</a><a href="/privacy-policy">p</a><a href="/services/customs">S</a></nav><p>We provide international freight forwarding and customs clearance.</p></body></html>'
        about='<html><body><p>Founded in 1998 in Nhava Sheva, we run weekly LCL consolidation to Jebel Ali for pharma exporters.</p></body></html>'
        services='<html><body><p>Our customs team files bills of entry for over two hundred importers every month across western India.</p></body></html>'
        pages={'/robots.txt':page(404),'/':page(body=home),'/about-us':page(body=about),'/services/customs':page(body=services)}
        with patch('acquisition.website.request_page',side_effect=lambda host,path:pages[path]) as fetch:
            result=website_research({'domain':'company.co'})
        self.assertEqual([e['url'] for e in result],['https://company.co/','https://company.co/about-us','https://company.co/services/customs'])
        self.assertTrue(all(e['source_kind']=='website' for e in result))
        self.assertNotIn('/privacy-policy',[c.args[1] for c in fetch.call_args_list])
    def test_subpage_failure_keeps_homepage(self):
        home='<html><body><a href="/about">About</a><p>We provide international freight forwarding and customs clearance.</p></body></html>'
        def fetch(host,path):
            if path=='/about': raise ProviderError('down')
            return page(404) if path=='/robots.txt' else page(body=home)
        with patch('acquisition.website.request_page',side_effect=fetch):
            self.assertEqual(len(website_research({'domain':'company.co'})),1)

class FreeResearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.db=connect(self.tmp.name+'/test.db')
        self.cid=campaign_create(self.db,{'name':'Freight','offer':'Document automation','objective':'Ask if relevant'})
        self.c=Config(ai_key='mock',ai_model='mock',max_followups=0,ai_input_inr=10,ai_output_inr=20)
        self.text='We provide international freight forwarding and customs clearance.'
        self.evidence=[{'source_kind':'website','title':'Company','url':'https://company.co/','text':self.text,'retrieved_at':now()}]
        self.response={'choices':[{'message':{'content':json.dumps({'subject':'Documentation','body':'Could automated documentation be relevant to your services?','followups':[],'evidence_index':0,'evidence_quote':'international freight forwarding and customs clearance','fit':85,'risk_flags':[]})}}],'usage':{'prompt_tokens':100,'completion_tokens':50}}
    def tearDown(self):self.db.close();self.tmp.cleanup()
    def lead(self,addr='ops@company.co',notes=''):
        return add_lead(self.db,{'campaign_id':self.cid,'company':'Company','domain':'company.co','email':addr,'verified':True,'notes':notes})
    def test_free_website_is_default_and_bulk_review_eligible(self):
        lead=self.lead();self.assertEqual(self.c.resolved_research_mode(),'website')
        with patch('acquisition.campaigns.website_research',return_value=self.evidence) as website,patch('acquisition.campaigns.research') as brave,patch('acquisition.campaigns.generate',return_value=self.response):
            self.assertEqual(prepare_campaigns(self.db,self.c),1);brave.assert_not_called();website.assert_called_once()
        self.assertEqual(preview(self.db,self.c,self.cid)['count'],1)
        costs=self.db.execute('SELECT kind,estimated_inr FROM usage_records ORDER BY id').fetchall()
        self.assertEqual(tuple(costs[0]),('website',0.0));self.assertAlmostEqual(costs[1][1],0.002)
    def test_reuse_same_domain_even_with_quota_exhausted(self):
        self.lead();self.lead('sales@company.co');self.c.research_limit=1
        with patch('acquisition.campaigns.website_research',return_value=self.evidence) as website,patch('acquisition.campaigns.generate',return_value=self.response):
            self.assertEqual(prepare_campaigns(self.db,self.c),2);website.assert_called_once()
    def test_auto_uses_imported_notes_if_website_no_evidence(self):
        lead=self.lead(notes=self.text)
        with patch('acquisition.campaigns.website_research',return_value=[]),patch('acquisition.campaigns.generate',return_value=self.response),patch('acquisition.campaigns.research') as brave:
            self.assertEqual(prepare_campaigns(self.db,self.c),1);brave.assert_not_called()
        row=self.db.execute('SELECT * FROM leads WHERE id=?',(lead,)).fetchone()
        self.assertEqual(row['status'],'REVIEW');self.assertEqual(row['batch_eligible'],0)
        self.assertEqual(json.loads(row['evidence'])[0]['source_kind'],'notes')
        with self.assertRaises(ValueError):preview(self.db,self.c,self.cid)
    def test_notes_mode_no_network_and_edit_after_flag(self):
        self.c.research_mode='notes';self.c.research_limit=0;lead=self.lead()
        with patch('acquisition.campaigns.website_research') as website,patch('acquisition.campaigns.research') as brave,patch('acquisition.campaigns.generate',return_value=self.response):
            self.assertEqual(prepare_campaigns(self.db,self.c),0)
            self.assertEqual(self.db.execute('SELECT status FROM leads WHERE id=?',(lead,)).fetchone()[0],'RESEARCH_REVIEW')
            update_notes(self.db,lead,self.text)
            self.assertEqual(prepare_campaigns(self.db,self.c),1)
            website.assert_not_called();brave.assert_not_called()
    def test_explicit_website_mode_ignores_old_brave_key(self):
        self.c.brave_key='old-key';self.c.research_mode='website';self.lead()
        with patch('acquisition.campaigns.website_research',return_value=self.evidence),patch('acquisition.campaigns.research') as brave,patch('acquisition.campaigns.generate',return_value=self.response):
            self.assertEqual(prepare_campaigns(self.db,self.c),1);brave.assert_not_called()
    def test_failed_website_does_not_fake_evidence(self):
        lead=self.lead()
        with patch('acquisition.campaigns.website_research',return_value=[]),patch('acquisition.campaigns.generate') as model:
            self.assertEqual(prepare_campaigns(self.db,self.c),0);model.assert_not_called()
        self.assertEqual(self.db.execute('SELECT status FROM leads WHERE id=?',(lead,)).fetchone()[0],'RESEARCH_REVIEW')
    def test_missing_brave_key_in_explicit_brave_mode(self):
        self.c.research_mode='brave';lead=self.lead()
        with patch('acquisition.campaigns.research') as brave,patch('acquisition.campaigns.website_research') as website:
            self.assertEqual(prepare_campaigns(self.db,self.c),0);brave.assert_not_called();website.assert_not_called()
        self.assertEqual(self.db.execute('SELECT status FROM leads WHERE id=?',(lead,)).fetchone()[0],'NEW')
