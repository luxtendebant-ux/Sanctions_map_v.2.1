"""Deterministic completion gate, not a legal reviewer. Never reads private keys."""
import argparse
import concurrent.futures
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import urllib.request
from zoneinfo import ZoneInfo

ZONE=ZoneInfo('Europe/Amsterdam')
SECTIONS=['compliance-map','methodology-sources','export-control','russian-measures','bringing-to-justice','fatca-crs-ors','restricted']
SITE='https://luxtendebant-ux.github.io/Sanctions_map_v.2.1/'

def load(p):
    try:return json.loads(p.read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):return {}

def sha(b):return hashlib.sha256(b).hexdigest()

def same_day(stamp,day):
    try:return dt.datetime.fromisoformat(stamp.replace('Z','+00:00')).astimezone(ZONE).date()==day
    except (ValueError,TypeError,AttributeError):return False

def excluded_fingerprints(html):
    result={};decoder=json.JSONDecoder()
    for m in re.finditer(r'(?:let|const)\s+((?:EVENTS|WORKPLACE)_[A-Z_]+)\s*=\s*',html):
        start=m.end()
        try:_,n=decoder.raw_decode(html[start:]);raw=html[start:start+n]
        except ValueError:raw=html[start:html.find(';',start)]
        result[m.group(1)]=sha(raw.encode())
    if 'EVENTS_ENCRYPTED' not in result:raise ValueError('Excluded events payload missing')
    ws=re.search(r'<!-- WS-SCRIPTS-START -->(.*?)<!-- WS-SCRIPTS-END -->',html,re.S)
    if not ws:raise ValueError('Excluded workplace implementation missing')
    result['WORKPLACE_IMPLEMENTATION']=sha(ws.group(0).encode())
    return result

def audit_valid(audit,day):
    return audit.get('full_substantive_cycle_complete') is True and audit.get('cut')==day.strftime('%d.%m.%Y') and set(audit.get('reviewed_sections',[]))==set(SECTIONS)

def private_valid(private,day):
    return same_day(private.get('completed_at'),day) and all(private.get(k) is True for k in ['all_measures_checked','watchlist_checked','beneficiaries_checked'])

def proof_valid(proof,digest):
    runs=proof.get('workflows',[]);files=proof.get('public_files',[])
    return proof.get('html_sha256')==digest and {r.get('name') for r in runs if r.get('conclusion')=='success'}>={'Индекс, календарь и проверка источников','Публикация GitHub Pages'} and {f.get('file') for f in files if f.get('status')==200}>={'index.html','map-data-open.json','screen-index.json','deadlines.ics','status.json'} and any(f.get('file')=='index.html' and f.get('sha256')==digest for f in files)

def remote_proof(digest):
    def fetch(name):
        req=urllib.request.Request(SITE+name,headers={'User-Agent':'cm21-daily-completion/1','Cache-Control':'no-cache'})
        with urllib.request.urlopen(req,timeout=25) as r:
            raw=r.read(30_000_001)
            if len(raw)>30_000_000:raise ValueError('Public file too large')
            return {'file':name,'status':r.status,'sha256':sha(raw)}
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:files=list(pool.map(fetch,['index.html','map-data-open.json','screen-index.json','deadlines.ics','status.json']))
    if not all(f['status']==200 for f in files) or files[0]['sha256']!=digest:raise ValueError('Public bytes differ')
    return files

def inspect(root,now=None,remote=False):
    now=now or dt.datetime.now(dt.timezone.utc);local=now.astimezone(ZONE);day=local.date()
    base={'schema':'cm21-full-update-gate/1','checked_at':local.isoformat(timespec='seconds'),'timezone':'Europe/Amsterdam','required_sections':SECTIONS,'legal_review_performed':False}
    if local.weekday()>4 or local.hour<1:return dict(base,due=False,phase='outside_schedule')
    journal=load(root/'.codex/daily-release-review.json');private=load(root/'.codex/restricted-daily-review.json')
    audit_path=root/journal.get('audit_path','.codex/missing-audit.json');audit=load(audit_path)
    if not audit_valid(audit,day) or not private_valid(private,day):return dict(base,due=True,phase='audit',reason='current_substantive_seven_section_audit_missing')
    html=(root/'repo-remote/index.html').read_bytes();digest=sha(html);attest=load(root/'repo-remote/validation-attestation.json')
    valid=attest.get('html_sha256')==digest and attest.get('cut')==day.strftime('%d.%m.%Y') and all(attest.get(k) is True for k in ['secure_map','private_smoke','visual'])
    if not valid:return dict(base,due=True,phase='validation',reason='current_exact_html_validation_missing')
    proof=load(root/journal.get('proof_path','.codex/missing-proof.json'))
    if not proof_valid(proof,digest):return dict(base,due=True,phase='publication',reason='successful_workflows_and_public_sha_missing')
    if journal.get('schema')!='cm21-daily-release/2' or journal.get('html_sha256')!=digest or journal.get('audit_sha256')!=sha(audit_path.read_bytes()) or journal.get('status')!='complete':return dict(base,due=True,phase='record',reason='completion_record_missing')
    if remote:
        try:remote_proof(digest)
        except Exception as e:return dict(base,due=True,phase='publication',reason='public_verification_unavailable',error_type=type(e).__name__)
    return dict(base,due=False,phase='complete',cut=day.strftime('%d.%m.%Y'),html_sha256=digest,coverage=audit.get('coverage','explicit_limits'))

def assert_writer(root):
    lease=load(root/'.codex/project-run.lock')
    if not lease or lease.get('owner')!=os.environ.get('CM21_LEASE_OWNER') or lease.get('lease_id')!=os.environ.get('CM21_LEASE_ID'):raise ValueError('Use project-lock.ps1 -Action Run')

def write(path,value):
    temp=path.with_suffix(path.suffix+'.tmp');temp.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');os.replace(temp,path)

def record(root,audit_path,proof_path,baseline_path):
    assert_writer(root);day=dt.datetime.now(ZONE).date();audit=load(audit_path);private=load(root/'.codex/restricted-daily-review.json')
    if not audit_valid(audit,day) or not private_valid(private,day):raise ValueError('Substantive audit incomplete; do not certify legal work from tests')
    digest=sha((root/'repo-remote/index.html').read_bytes());proof=load(proof_path);attest=load(root/'repo-remote/validation-attestation.json')
    if attest.get('html_sha256')!=digest or attest.get('cut')!=day.strftime('%d.%m.%Y') or not all(attest.get(k) is True for k in ['secure_map','private_smoke','visual']):raise ValueError('Exact HTML attestation missing')
    if not proof_valid(proof,digest):raise ValueError('Both successful workflows and public proof required')
    baseline=load(baseline_path)
    if baseline.get('excluded_fingerprints')!=excluded_fingerprints((root/'repo-remote/index.html').read_text(encoding='utf-8')):raise ValueError('An unrequested events/workplace payload changed')
    remote_proof(digest)
    value={'schema':'cm21-daily-release/2','status':'complete','completed_at':dt.datetime.now(ZONE).isoformat(timespec='seconds'),'cut':day.strftime('%d.%m.%Y'),'reviewed_sections':SECTIONS,'html_sha256':digest,'audit_path':str(audit_path.relative_to(root)),'audit_sha256':sha(audit_path.read_bytes()),'proof_path':str(proof_path.relative_to(root)),'excluded_fingerprints':baseline['excluded_fingerprints'],'coverage':audit.get('coverage','explicit_limits'),'operator_review':'not_reviewed'}
    write(root/'.codex/daily-release-review.json',value);return value

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);ap.add_argument('--remote',action='store_true');ap.add_argument('--capture',type=Path);ap.add_argument('--record',action='store_true');ap.add_argument('--checkpoint',action='store_true');ap.add_argument('--audit',type=Path);ap.add_argument('--proof',type=Path);ap.add_argument('--baseline',type=Path);a=ap.parse_args();root=a.root.resolve()
    if a.capture:
        assert_writer(root)
        if a.capture.exists():
            baseline=load(a.capture)
            if baseline.get('cut')!=dt.datetime.now(ZONE).strftime('%d.%m.%Y'):raise ValueError('Use a dated baseline path')
        else:write(a.capture,{'cut':dt.datetime.now(ZONE).strftime('%d.%m.%Y'),'excluded_fingerprints':excluded_fingerprints((root/'repo-remote/index.html').read_text(encoding='utf-8'))})
        print(json.dumps({'captured':True}));return
    if a.checkpoint:
        assert_writer(root);audit_path=a.audit.resolve();audit=load(audit_path)
        if not audit_valid(audit,dt.datetime.now(ZONE).date()) or not private_valid(load(root/'.codex/restricted-daily-review.json'),dt.datetime.now(ZONE).date()):raise ValueError('Cannot checkpoint an incomplete substantive audit')
        write(root/'.codex/daily-release-review.json',{'schema':'cm21-daily-release/2','status':'audit_complete_pending_publication','audit_path':str(audit_path.relative_to(root)),'audit_sha256':sha(audit_path.read_bytes()),'proof_path':str(a.proof.resolve().relative_to(root))})
        print(json.dumps({'checkpointed':True,'publication_complete':False}));return
    if a.record:
        result=record(root,a.audit.resolve(),a.proof.resolve(),a.baseline.resolve());print(json.dumps({'recorded':True,'cut':result['cut']}));return
    print(json.dumps(inspect(root,remote=a.remote),ensure_ascii=False))

if __name__=='__main__':main()
