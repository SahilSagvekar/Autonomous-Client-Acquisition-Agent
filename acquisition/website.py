"""Free, bounded public HTTPS research: homepage plus a few same-site pages (about, services, case studies, news, careers). Never use imported URLs as arbitrary fetch targets."""
import http.client
import ipaddress
import re
import socket
import ssl
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from .db import domain_name, now
from .providers import ProviderError

AGENT='AcquisitionAgentResearch'
LIMIT=256*1024
TIMEOUT=5
DEADLINE=10
EXTRA_PAGES=4
CRAWL_BUDGET=25
# Pages most likely to hold specific, personalizable facts, best first.
PAGE_HINTS=('about','service','solution','what-we-do','industr','sector','case','client','customer','project','portfolio',
            'product','news','blog','press','media','award','career','job','team','leadership','founder','history')
SKIP_HINTS=('login','signin','sign-in','register','cart','checkout','account','privacy','terms','cookie','policy','legal',
            'wp-admin','wp-json','feed','/tag/','/category/','/author/','.pdf','.jpg','.jpeg','.png','.gif','.zip','.doc','.xls')

def public_addresses(host):
    # Resolve and pin to checked addresses; block loopback, private, link-local,
    # shared/special-purpose and multicast networks, including IPv4-mapped IPv6.
    if len(host)>253 or not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?',host):
        raise ProviderError('Invalid public website hostname')
    if host.endswith(('.local','.internal','.localhost','.test','.invalid','.example','.lan','.home','.onion')):
        raise ProviderError('Non-public website hostname')
    try: answers=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM,proto=socket.IPPROTO_TCP)
    except OSError: raise ProviderError('Website DNS lookup failed') from None
    addresses=[]
    for family,_,_,_,addr in answers:
        try:
            ip=ipaddress.ip_address(addr[0])
            ip=getattr(ip,'ipv4_mapped',None) or ip
        except ValueError: raise ProviderError('Invalid website address') from None
        if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local:
            raise ProviderError('Website resolves to a non-public or special address')
        if str(ip) not in addresses: addresses.append(str(ip))
    if not addresses: raise ProviderError('Website has no public address')
    return addresses

def request_page(host,path):
    """HTTPS only, checked and pinned DNS, no proxies, no automatic redirects."""
    addresses=public_addresses(host)
    context=ssl.create_default_context()
    conn=http.client.HTTPSConnection(host,443,timeout=TIMEOUT,context=context)
    raw=None
    try:
        # Pin connection to one validated numeric IP; retain hostname for TLS.
        raw=socket.create_connection((sorted(addresses,key=lambda ip: ':' in ip)[0],443),timeout=TIMEOUT)
        conn.sock=context.wrap_socket(raw,server_hostname=host)
        raw=None
        conn.request('GET',path,headers={'User-Agent':AGENT+'/1.0','Accept':'text/html, text/plain, application/xhtml+xml','Accept-Encoding':'identity','Connection':'close'})
        res=conn.getresponse()
        headers={k.lower():v for k,v in res.getheaders()}
        if res.status!=200: return res.status,headers,''
        if headers.get('content-encoding','identity').lower().strip() not in ('','identity'):
            raise ProviderError('Unsupported website response encoding')
        content_type=headers.get('content-type','').lower()
        if not any(content_type.startswith(t) for t in ('text/html','application/xhtml+xml','text/plain')):
            return res.status,headers,''
        end=time.monotonic()+DEADLINE; chunks=[];size=0
        while size<LIMIT:
            if time.monotonic()>end: raise ProviderError('Website response timed out')
            chunk=res.read1(min(16384,LIMIT-size))
            if not chunk: break
            chunks.append(chunk);size+=len(chunk)
        if path=='/robots.txt' and size>=LIMIT: raise ProviderError('Website access policy too large')
        return res.status,headers,b''.join(chunks).decode('utf-8',errors='replace')
    except (OSError,ssl.SSLError,http.client.HTTPException,ValueError):
        raise ProviderError('Public website connection failed') from None
    finally:
        conn.close()
        if raw is not None: raw.close()

def robots_checker(host):
    status,headers,body=request_page(host,'/robots.txt')
    if status in (404,410): return lambda path: True
    if status!=200 or not headers.get('content-type','').lower().startswith('text/plain'): return lambda path: False
    parser=RobotFileParser()
    parser.parse(body.splitlines())
    return lambda path: parser.can_fetch(AGENT,'https://'+host+path)

def allowed_by_robots(host,path):
    return robots_checker(host)(path)

class VisibleText(HTMLParser):
    SKIP={'script','style','noscript','template','svg','nav','footer','header','form','iframe','head'}
    BLOCK={'p','div','section','article','main','li','h1','h2','h3','h4','br','td','tr'}
    def __init__(self):
        super().__init__(convert_charrefs=True);self.ignored=[];self.parts=[];self.title=[];self.in_title=False;self.links=[]
    def handle_starttag(self,tag,attrs):
        if tag=='title': self.in_title=True
        if tag=='a' and len(self.links)<400:
            href=dict(attrs).get('href')
            if href: self.links.append(href)
        if self.ignored:
            if tag in self.SKIP: self.ignored.append(tag)
            return
        if tag in self.SKIP: self.ignored.append(tag)
        elif tag in self.BLOCK: self.parts.append(' ')
    def handle_endtag(self,tag):
        if tag=='title': self.in_title=False
        if self.ignored:
            if tag==self.ignored[-1]: self.ignored.pop()
            return
        if tag in self.BLOCK: self.parts.append(' ')
    def handle_data(self,data):
        if self.in_title: self.title.append(data)
        if not self.ignored: self.parts.append(data)

def parse_page(body):
    parser=VisibleText()
    try: parser.feed(body);parser.close()
    except Exception: return None
    return ' '.join(' '.join(parser.title).split())[:150],' '.join(' '.join(parser.parts).split()),parser.links

def candidate_paths(links,host,home_path):
    seen={home_path.rstrip('/') or '/'};ranked=[]
    for href in links:
        try: url=urlsplit(urljoin('https://'+host+'/',href.strip()))
        except ValueError: continue
        if url.scheme!='https' or url.hostname!=host or url.port not in (None,443) or url.username or url.password: continue
        path=url.path or '/';low=path.lower();key=path.rstrip('/') or '/'
        if key in seen or len(path)>200 or any(ord(ch)<32 or ord(ch)>126 for ch in path) or any(h in low for h in SKIP_HINTS): continue
        rank=next((i for i,h in enumerate(PAGE_HINTS) if h in low),None)
        if rank is None: continue
        seen.add(key);ranked.append((rank,path.count('/'),path))
    return [path for *_,path in sorted(ranked)][:EXTRA_PAGES]

def website_research(lead):
    root=domain_name(lead['domain'])
    if not root: return []
    host=root;path='/'
    allowed_hosts={root,'www.'+root}
    for hop in range(2):
        can_fetch=robots_checker(host)
        if not can_fetch(path): return []
        status,headers,body=request_page(host,path)
        if status in (301,302,303,307,308) and hop==0:
            try:
                url=urlsplit(urljoin('https://'+host+path,headers.get('location','')))
                if url.scheme!='https' or url.hostname not in allowed_hosts or url.port not in (None,443) or url.username or url.password or url.query: return []
                host=url.hostname;path=url.path or '/'
                if len(path)>512 or any(ord(ch)<32 or ord(ch)>126 for ch in path): return []
            except ValueError: return []
            continue
        if status!=200 or not body: return []
        if not headers.get('content-type','').lower().startswith(('text/html','application/xhtml+xml')): return []
        page=parse_page(body)
        if not page: return []
        title,visible,links=page
        if len(visible)<40: return []
        evidence=[{'url':'https://'+host+path,'title':title or host,'text':visible[:3500],'retrieved_at':now(),'source_kind':'website'}]
        # Best effort: extra pages give specific hooks; any failure just skips that page.
        deadline=time.monotonic()+CRAWL_BUDGET
        for sub in candidate_paths(links,host,path):
            if time.monotonic()>deadline: break
            try:
                if not can_fetch(sub): continue
                sub_status,sub_headers,sub_body=request_page(host,sub)
            except ProviderError: continue
            if sub_status!=200 or not sub_body or not sub_headers.get('content-type','').lower().startswith(('text/html','application/xhtml+xml')): continue
            sub_page=parse_page(sub_body)
            if not sub_page: continue
            sub_title,sub_text,_=sub_page
            sub_text=sub_text[:2000]
            if len(sub_text)<80 or any(sub_text==e['text'] for e in evidence): continue
            evidence.append({'url':'https://'+host+sub,'title':sub_title or host,'text':sub_text,'retrieved_at':now(),'source_kind':'website'})
        return evidence
    return []

def notes_evidence(lead):
    notes=' '.join(str(lead['notes'] or '').split())[:1000]
    if len(notes)<12: return []
    return [{'url':'','title':'Imported operator notes (not independently verified)','text':notes,'retrieved_at':now(),'source_kind':'notes'}]
