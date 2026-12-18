"""Bounded CSV and XLSX ingestion; verification remains an operator assertion."""
import base64, csv, io, zipfile
from .db import add_lead, email_address, domain_name, work_email, PERSONAL_DOMAINS

MAX_FILE=20_000_000
MAX_EXPANDED=100_000_000

def import_contacts(db,campaign_id,filename,payload):
    if not db.execute('SELECT 1 FROM campaigns WHERE id=?',(campaign_id,)).fetchone():
        raise ValueError('Choose a valid campaign')
    try: raw=base64.b64decode(payload,validate=True)
    except Exception: raise ValueError('Invalid file encoding') from None
    if not 0<len(raw)<=MAX_FILE: raise ValueError('File must be at most 20 MB')
    if filename.lower().endswith('.csv'):
        try: rows=csv.reader(io.StringIO(raw.decode('utf-8-sig')))
        except UnicodeError: raise ValueError('CSV must use UTF-8 encoding') from None
        return _import(db,campaign_id,rows,'CSV import')
    if not filename.lower().endswith('.xlsx'): raise ValueError('Use .csv or .xlsx (no macros)')
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            members=archive.infolist()
            if len(members)>1000 or sum(x.file_size for x in members)>MAX_EXPANDED:
                raise ValueError('Expanded Excel file is too large')
            for part in members:
                if part.filename.lower().endswith(('.xml','.rels')):
                    content=archive.read(part)
                    if b'\x00' in content or b'<!DOCTYPE' in content.upper() or b'<!ENTITY' in content.upper():
                        raise ValueError('Unsupported XML in Excel workbook')
        from openpyxl import load_workbook
        wb=load_workbook(io.BytesIO(raw),read_only=True,data_only=False,keep_links=False)
    except ValueError: raise
    except Exception: raise ValueError('Unable to read Excel workbook') from None
    try:
        ws=wb['Leads'] if 'Leads' in wb.sheetnames else wb.active
        # Actual Excel format row limit; never expand artificially into all columns.
        if (ws.max_column or 0)>64 or (ws.max_row or 0)>1_048_576:
            raise ValueError('Excel sheet has unsupported dimensions; keep only contact columns')
        return _import(db,campaign_id,ws.iter_rows(max_col=ws.max_column or 64,max_row=ws.max_row or 1_048_576,values_only=True),'Excel import')
    finally: wb.close()

def _import(db,campaign_id,rows,source):
    headers=[str(v or '').strip().lower() for v in next(iter(rows),())]
    if 'email' not in headers or len(headers)>64 or headers.count('email')!=1:
        raise ValueError('Use the template: row 1 must include a unique email header')
    if len([h for h in headers if h])!=len(set(h for h in headers if h)):
        raise ValueError('Duplicate column headers')
    counts={'added':0,'skipped':0,'invalid':0,'needs_verification':0}
    for values in rows:
        if not any(v is not None and str(v).strip() for v in values): continue
        row=dict(zip(headers,values))
        email=email_address(row.get('email'))
        if not email: counts['invalid']+=1; continue
        domain=domain_name(row.get('domain') or email.rsplit('@',1)[1])
        if not work_email(email,domain): counts['invalid']+=1; continue
        row.update(email=email,domain=domain,company=row.get('company') or domain,
                   source=source,campaign_id=campaign_id,
                   verified=str(row.get('verified','')).strip().lower() in {'true','yes','1','verified'})
        try: key=add_lead(db,row)
        except ValueError: counts['invalid']+=1; continue
        counts['added' if key else 'skipped']+=1
        if key and not row['verified']: counts['needs_verification']+=1
    return counts
