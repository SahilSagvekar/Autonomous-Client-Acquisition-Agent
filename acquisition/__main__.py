import argparse,json,base64
from pathlib import Path
from contextlib import closing
from .config import Config
from .db import connect
from .worker import cycle,exclusive
from .pipeline import import_csv,prepare,summary
from .webapp import serve
from .campaigns import prepare_campaigns
from .imports import import_contacts

def main():
    parser=argparse.ArgumentParser(description='Autonomous Client Acquisition Agent')
    sub=parser.add_subparsers(dest='command',required=True)
    server=sub.add_parser('serve',help='Run dashboard and worker')
    server.add_argument('--no-worker',action='store_true')
    sub.add_parser('run',help='Execute one discovery/preparation/delivery cycle')
    sub.add_parser('status',help='Show local pipeline metrics')
    sub.add_parser('prepare',help='Prepare draft sequences for verified contacts')
    imp=sub.add_parser('import',help='Import a CSV of business leads')
    imp.add_argument('path')
    imp.add_argument('--campaign',type=int,default=1)
    args=parser.parse_args(); c=Config.from_env()
    if args.command=='serve':
        serve(c,not args.no_worker);return
    if args.command=='run':
        result=cycle(c,force_discovery=True)
    else:
        with exclusive(c),closing(connect(c.db)) as db:
            if args.command=='import': result=import_contacts(db,args.campaign,Path(args.path).name,base64.b64encode(Path(args.path).read_bytes()).decode())
            elif args.command=='prepare': result={'prepared':prepare_campaigns(db,c)+prepare(db,c)}
            else: result=summary(db)
    print(json.dumps(result,indent=2))
if __name__=='__main__': main()
