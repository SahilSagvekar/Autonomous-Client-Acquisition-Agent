import os, math
from pathlib import Path
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

def load_env(path='.env'):
    if Path(path).exists():
        for line in Path(path).read_text().splitlines():
            if not line.strip() or line.lstrip().startswith('#') or '=' not in line:
                continue
            key, val = line.split('=', 1)
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))

def env(key, default=''):
    return os.getenv(key, default)

def yes(key):
    return env(key).lower() in {'1', 'true', 'yes'}

def number(key, default, low, high):
    value = int(env(key, str(default)))
    if not low <= value <= high:
        raise ValueError(f'{key} must be between {low} and {high}')
    return value

def split(key, default=''):
    return tuple(x.strip() for x in env(key, default).split(',') if x.strip())

@dataclass
class Config:
    db: str = 'data/acquisition.sqlite3'
    brand: str = 'Your business'
    sender_name: str = 'Sahil'
    sender_email: str = ''
    postal_address: str = ''
    offer: str = 'Workflow automation, document processing and reporting integrations for freight forwarders'
    keywords: str = 'freight forwarding'
    titles: tuple = ('Founder', 'Managing Director', 'Head of Operations', 'Operations Director')
    locations: tuple = ('India', 'United Arab Emirates', 'United Kingdom')
    timezone: str = 'Asia/Kolkata'
    discovery_hour: int = 7
    discovery_limit: int = 20
    enrichment_limit: int = 20
    research_mode: str = 'auto'
    research_limit: int = 20
    ai_limit: int = 20
    prepare_batch: int = 5
    approval_batch: int = 25
    ai_input_inr: float = 0
    ai_output_inr: float = 0
    research_inr: float = 0
    daily_send_limit: int = 10
    min_send_interval: int = 120
    max_followups: int = 2
    apollo_key: str = field(default='', repr=False)
    brave_key: str = field(default='', repr=False)
    ai_key: str = field(default='', repr=False)
    ai_base: str = 'https://api.openai.com/v1'
    ai_model: str = ''
    ai_reasoning: str = ''
    enable_discovery: bool = False
    enable_enrichment: bool = False
    live_send: bool = False
    smtp_host: str = ''
    smtp_port: int = 465
    smtp_ssl: bool = True
    smtp_user: str = ''
    smtp_password: str = field(default='', repr=False)
    imap_host: str = ''
    imap_port: int = 993
    imap_user: str = ''
    imap_password: str = field(default='', repr=False)
    admin_password: str = field(default='', repr=False)
    telegram_token: str = field(default='', repr=False)
    telegram_chat: str = ''
    host: str = '127.0.0.1'
    port: int = 8080

    def resolved_research_mode(self):
        if self.research_mode=='auto':
            return 'brave' if self.brave_key else 'website'
        return self.research_mode

    @classmethod
    def from_env(cls):
        load_env()
        c = cls(
            db=env('DB_PATH','data/acquisition.sqlite3'), brand=env('BUSINESS_NAME','Your business'),
            sender_name=env('SENDER_NAME','Sahil'), sender_email=env('SENDER_EMAIL'),
            postal_address=env('POSTAL_ADDRESS'), offer=env('SERVICE_OFFER',cls.offer),
            keywords=env('TARGET_KEYWORDS',cls.keywords), titles=split('TARGET_TITLES',','.join(cls.titles)),
            locations=split('TARGET_LOCATIONS',','.join(cls.locations)), timezone=env('TIMEZONE','Asia/Kolkata'),
            discovery_hour=number('DISCOVERY_HOUR',7,0,23),
            discovery_limit=number('DISCOVERY_LIMIT',20,1,50),
            enrichment_limit=number('ENRICHMENT_LIMIT',20,0,50),
            research_mode=env('RESEARCH_MODE','auto').strip().lower(), research_limit=number('RESEARCH_LIMIT',20,0,100000), ai_limit=number('AI_LIMIT',20,0,100000),
            prepare_batch=number('PREPARE_BATCH',5,1,20), approval_batch=number('APPROVAL_BATCH',25,1,100),
            ai_input_inr=float(env('AI_INPUT_INR_PER_MILLION','0')),ai_output_inr=float(env('AI_OUTPUT_INR_PER_MILLION','0')),
            research_inr=float(env('BRAVE_INR_PER_REQUEST','0')),
            daily_send_limit=number('DAILY_SEND_LIMIT',10,1,500),
            min_send_interval=number('MIN_SEND_INTERVAL',120,60,3600),
            max_followups=number('MAX_FOLLOWUPS',2,0,2),
            apollo_key=env('APOLLO_API_KEY'), brave_key=env('BRAVE_API_KEY'), ai_key=env('OPENAI_API_KEY'),
            ai_base=env('OPENAI_BASE_URL','https://api.openai.com/v1'), ai_model=env('OPENAI_MODEL'), ai_reasoning=env('OPENAI_REASONING_EFFORT').strip().lower(),
            enable_discovery=yes('ENABLE_DISCOVERY'), enable_enrichment=yes('ENABLE_ENRICHMENT'),
            live_send=yes('LIVE_SEND'), smtp_host=env('SMTP_HOST'), smtp_port=number('SMTP_PORT',465,1,65535),
            smtp_ssl=env('SMTP_SSL','true').lower() in {'1','true','yes'}, smtp_user=env('SMTP_USER'),
            smtp_password=env('SMTP_PASSWORD'), imap_host=env('IMAP_HOST'), imap_port=number('IMAP_PORT',993,1,65535),
            imap_user=env('IMAP_USER'), imap_password=env('IMAP_PASSWORD'),
            admin_password=env('ADMIN_PASSWORD'), telegram_token=env('TELEGRAM_BOT_TOKEN'),
            telegram_chat=env('TELEGRAM_CHAT_ID'), host=env('HOST','127.0.0.1'), port=number('PORT',8080,1,65535),
        )
        if c.research_mode not in ('auto','website','notes','brave'):
            raise ValueError("RESEARCH_MODE must be auto, website, notes, or brave")
        if any(not math.isfinite(x) or x<0 for x in (c.ai_input_inr,c.ai_output_inr,c.research_inr)):
            raise ValueError("API price estimates must be finite nonnegative numbers")
        ZoneInfo(c.timezone)
        return c
