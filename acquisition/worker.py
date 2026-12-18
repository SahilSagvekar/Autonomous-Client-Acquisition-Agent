from contextlib import contextmanager, closing
from pathlib import Path
import fcntl, time
from datetime import datetime
from zoneinfo import ZoneInfo
from .db import *
from .pipeline import prepare, summary
from .providers import discover, notify
from .mail import recover_uncertain, dispatch, sync_inbox
from .campaigns import prepare_campaigns
from .telegram import poll

@contextmanager
def exclusive(c):
    path=Path(c.db+'.lock');path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a') as fd:
        try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise RuntimeError('Worker busy; try again shortly') from None
        try: yield
        finally: fcntl.flock(fd,fcntl.LOCK_UN)

def cycle(c,force_discovery=False):
    with exclusive(c), closing(connect(c.db)) as db:
        recover_uncertain(db)
        result={'discovery':{},'prepared':0,'delivery':{}}
        try: poll(db,c)
        except Exception:
            with tx(db): log(db,'telegram_error','Telegram polling failed; check bot token, private chat ID and webhook settings')
        # Each provider failure is isolated from unrelated stages.
        try:
            if c.live_send:
                result['delivery']=dispatch(db,c)
            elif c.imap_host and c.imap_user and c.imap_password:
                result['delivery']={'sent':0,'replies':sync_inbox(db,c),'note':'Live sending disabled'}
        except Exception as exc:
            with tx(db): log(db,'mail_error',type(exc).__name__+': inbox sync failed; delivery paused')
            result['delivery']={'sent':0,'note':'Inbox sync failed; delivery paused'}
        today=local_day(c); hour=datetime.now(ZoneInfo(c.timezone)).hour
        if force_discovery or (c.enable_discovery and hour>=c.discovery_hour and setting(db,'last_discovery_day')!=today):
            try:
                result['discovery']=discover(db,c)
                with tx(db): set_setting(db,'last_discovery_day',today)
            except Exception as exc:
                with tx(db):
                    log(db,'discovery_error',type(exc).__name__+': check provider credentials and quota')
                    set_setting(db,'last_discovery_day',today)
                result['discovery']={'error':'Provider discovery failed'}
        try: result['prepared']=prepare_campaigns(db,c)+prepare(db,c)
        except Exception as exc:
            with tx(db): log(db,'prepare_error',type(exc).__name__+': draft preparation failed')
        with tx(db): set_setting(db,'last_cycle',now())
        stats=summary(db)
        if hour>=c.discovery_hour and setting(db,'last_digest_day')!=today and c.telegram_token and c.telegram_chat:
            try:
                notify(c,f"Client acquisition digest\nReview queue: {stats.get('REVIEW',0)}\nContact review: {stats.get('CONTACT_REVIEW',0)}\nInterested: {stats.get('INTERESTED',0)}\nReply review: {stats.get('REPLIED',0)}\nSend issues: {stats.get('SEND_REVIEW',0)}\nTotal leads: {stats['TOTAL']}")
            except Exception:
                with tx(db): log(db,'notification_error','Telegram digest failed')
            finally:
                with tx(db): set_setting(db,'last_digest_day',today)
        return result

def run_forever(c, stop_event):
    while not stop_event.is_set():
        try: cycle(c)
        except Exception as exc:
            print('Worker cycle failed:',type(exc).__name__,flush=True)
        stop_event.wait(60)
