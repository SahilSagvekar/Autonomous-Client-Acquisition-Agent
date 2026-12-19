import sqlite3, json, re
from pathlib import Path
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parseaddr
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

SCHEMA = """
CREATE TABLE IF NOT EXISTS campaigns(
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, offer TEXT NOT NULL, objective TEXT NOT NULL,
 instructions TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'ACTIVE', scheduled_at TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL, legacy INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO campaigns(id,name,offer,objective,instructions,status,scheduled_at,created_at,legacy) VALUES(1,'Legacy / individual review','','','', 'ACTIVE','','',1);
CREATE TABLE IF NOT EXISTS approval_batches(token TEXT PRIMARY KEY,campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
 status TEXT NOT NULL,created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS approval_items(token TEXT REFERENCES approval_batches(token),lead_id INTEGER REFERENCES leads(id),
 digest TEXT NOT NULL,PRIMARY KEY(token,lead_id));
CREATE TABLE IF NOT EXISTS usage_records(id INTEGER PRIMARY KEY,campaign_id INTEGER NOT NULL,kind TEXT NOT NULL,
 input_tokens INTEGER,output_tokens INTEGER,estimated_inr REAL,created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS leads(
 id INTEGER PRIMARY KEY, external_id TEXT UNIQUE, company TEXT NOT NULL, domain TEXT NOT NULL DEFAULT '',
 name TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '', email TEXT UNIQUE,
 verified INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL, evidence TEXT NOT NULL DEFAULT '[]',
 score INTEGER NOT NULL DEFAULT 0, reason TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'NEW',
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages(
 id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL REFERENCES leads(id), step INTEGER NOT NULL,
 subject TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'DRAFT', due_at TEXT,
 sent_at TEXT, message_id TEXT UNIQUE, error TEXT, UNIQUE(lead_id,step)
);
CREATE TABLE IF NOT EXISTS suppression(email TEXT PRIMARY KEY, reason TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, lead_id INTEGER, action TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS counters(day TEXT, action TEXT, count INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(day, action));
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS receipts(mailbox TEXT, uid TEXT, PRIMARY KEY(mailbox,uid));
CREATE INDEX IF NOT EXISTS due_messages ON messages(status,due_at);
CREATE INDEX IF NOT EXISTS lead_status ON leads(status);
"""
TERMINAL = ('REJECTED','SUPPRESSED','REPLIED','INTERESTED','NOT_INTERESTED','BOUNCED','COMPLETE')

def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')

def local_day(c):
    return datetime.now(ZoneInfo(c.timezone)).date().isoformat()

def email_address(value):
    value = str(value or '').strip().lower()
    if len(value)>254 or not re.fullmatch(r'[a-z0-9.!#$%&\'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+', value):
        return ''
    if any(x in value for x in ('..','email_not_unlocked','example.com','example.net','example.org')):
        return ''
    return value

def domain_name(value):
    raw = str(value or '').strip().lower()
    try:
        host = urlparse(raw if '://' in raw else 'https://'+raw).hostname or ''
        host = host.removeprefix('www.')
        return host if re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+)+',host) else ''
    except ValueError:
        return ''

PERSONAL_DOMAINS={'gmail.com','googlemail.com','outlook.com','hotmail.com','live.com','yahoo.com','yahoo.co.in','icloud.com','aol.com','proton.me','protonmail.com','mail.com','gmx.com','rediffmail.com'}
def work_email(email, domain):
    return bool(domain not in PERSONAL_DOMAINS and email and domain and (email.rsplit('@',1)[1] == domain or email.rsplit('@',1)[1].endswith('.'+domain)))

def connect(path):
    Path(path).parent.mkdir(parents=True,exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.execute('PRAGMA journal_mode=WAL')
    db.executescript(SCHEMA)
    with tx(db):
        columns={r['name'] for r in db.execute('PRAGMA table_info(leads)')}
        for name,ddl in {'campaign_id':'INTEGER NOT NULL DEFAULT 1 REFERENCES campaigns(id)',
                         'batch_eligible':'INTEGER NOT NULL DEFAULT 0','research_state':"TEXT NOT NULL DEFAULT ''",
                         'next_prepare_at':"TEXT NOT NULL DEFAULT ''",'notes':"TEXT NOT NULL DEFAULT ''",'scheduled_at':"TEXT NOT NULL DEFAULT ''"}.items():
            if name not in columns:
                # SQLite cannot add a NOT NULL defaulted foreign-key column to populated tables.
                db.execute(f'ALTER TABLE leads ADD COLUMN {name} '+ddl.replace(' REFERENCES campaigns(id)',''))
        for table, name, ddl in [('messages','scheduled_at',"TEXT NOT NULL DEFAULT ''"),('approval_batches','kind',"TEXT NOT NULL DEFAULT 'eligible'"),('campaigns','examples',"TEXT NOT NULL DEFAULT ''")]:
            if name not in {r['name'] for r in db.execute(f'PRAGMA table_info({table})')}:
                db.execute(f'ALTER TABLE {table} ADD COLUMN {name} {ddl}')
        db.execute('CREATE INDEX IF NOT EXISTS campaign_queue ON leads(campaign_id,status,next_prepare_at)')
    return db

@contextmanager
def tx(db):
    db.execute('BEGIN IMMEDIATE')
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise

def log(db, action, detail='', lead_id=None):
    db.execute('INSERT INTO events(lead_id,action,detail,created_at) VALUES(?,?,?,?)',(lead_id,action,str(detail)[:1500],now()))

def setting(db,key,default=''):
    row=db.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
    return row[0] if row else default

def set_setting(db,key,value):
    db.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,str(value)))

def consume(db,c,action,limit):
    with tx(db):
        day=local_day(c)
        db.execute('INSERT OR IGNORE INTO counters VALUES(?,?,0)',(day,action))
        n=db.execute('SELECT count FROM counters WHERE day=? AND action=?',(day,action)).fetchone()[0]
        if n>=limit: return False
        db.execute('UPDATE counters SET count=count+1 WHERE day=? AND action=?',(day,action))
        return True

def add_lead(db, item):
    company = ' '.join(str(item.get('company') or '').split())[:200]
    if not company: raise ValueError('Company is required')
    email = email_address(item.get('email'))
    domain = domain_name(item.get('domain') or item.get('website'))
    ext = str(item.get('external_id') or '').strip()[:200] or None
    verified = int(bool(item.get('verified')) and work_email(email,domain))
    with tx(db):
        if email and db.execute('SELECT 1 FROM suppression WHERE email=?',(email,)).fetchone():
            return None
        try:
            cur=db.execute('INSERT INTO leads(external_id,company,domain,name,title,email,verified,source,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
              (ext,company,domain,str(item.get('name') or '')[:120],str(item.get('title') or '')[:120],email or None,verified,str(item.get('source') or 'manual')[:300],now(),now()))
            db.execute('UPDATE leads SET campaign_id=?,notes=? WHERE id=?',(int(item.get('campaign_id',1)),str(item.get('notes') or '')[:1000],cur.lastrowid))
        except sqlite3.IntegrityError:
            return None
        log(db,'lead_added',item.get('source','manual'),cur.lastrowid)
        return cur.lastrowid

def stop(db, lead_id, status, reason, suppress=False):
    # Called under an existing transaction.
    lead=db.execute('SELECT * FROM leads WHERE id=?',(lead_id,)).fetchone()
    if not lead: raise ValueError('Lead not found')
    if lead['status']=='SUPPRESSED' and status!='SUPPRESSED': return
    db.execute('UPDATE leads SET status=?,updated_at=? WHERE id=?',(status,now(),lead_id))
    db.execute("UPDATE messages SET status='CANCELLED' WHERE lead_id=? AND status IN ('DRAFT','QUEUED','WAITING')",(lead_id,))
    if suppress and lead['email']:
        db.execute('INSERT OR IGNORE INTO suppression VALUES(?,?,?)',(lead['email'],reason,now()))
    log(db,status.lower(),reason,lead_id)
