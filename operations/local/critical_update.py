"""Critical queue coordination and scoped publication proof. Never decrypts data."""
import argparse
import contextlib
import ctypes
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
import urllib.parse
from zoneinfo import ZoneInfo
from digest_gate import atomic,load
import full_update_gate as full

ZONE=ZoneInfo('Europe/Amsterdam')
SCOPE=['executive-summary','export-control','russian-measures','bringing-to-justice']

@contextlib.contextmanager
def queue_lock(root,name='critical-queue.lock'):
 if name not in ('critical-queue.lock','critical-scan.lock'):raise ValueError('Invalid service lock name')
 path=root/'.codex'/name
 with path.open('a+b') as handle:
  handle.seek(0,2)
  if not handle.tell():handle.write(b'0');handle.flush()
  handle.seek(0)
  for attempt in range(50):
   try:
    if os.name=='nt':
     import msvcrt
     msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
    else:
     import fcntl
     fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    break
   except OSError:
    if attempt==49:raise RuntimeError('Critical queue busy; preserve pending')
    time.sleep(.02)
  try:yield
  finally:
   handle.seek(0)
   if os.name=='nt':msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
   else:fcntl.flock(handle.fileno(),fcntl.LOCK_UN)

def safe_path(root,value):
 path=(root/value).resolve()
 if not path.is_relative_to(root.resolve()):raise ValueError('Proof paths must stay inside the project')
 return path

def full_activity(root,codex_home=None,include_native=True):
 if include_native and worker_alive(load(root/'.codex/full-update-native-state.json',{})):
  return {'known':True,'active':True,'reason':'native_full_worker'}
 home=codex_home or Path.home()/'.codex'
 active=load(root/'.codex/full-update-automation.json',{}).get('automation_id')
 if not active:return {'known':False,'active':True,'reason':'full_automation_id_missing'}
 db=home/'sqlite/codex.db'
 try:
  with contextlib.closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as conn:
   rows=conn.execute("select thread_id,status from automation_runs where automation_id=? and status in ('IN_PROGRESS','RUNNING')",(active,)).fetchall()
  return {'known':True,'active':bool(rows),'automation_id':active,'threads':[r[0] for r in rows]}
 except (sqlite3.Error,OSError):return {'known':False,'active':True,'reason':'full_activity_unavailable'}

def worker_alive(state):
 if state.get('phase')!='processing' or not state.get('wrapper_pid'):return False
 if os.name!='nt':return True
 from ctypes import wintypes
 kernel=ctypes.WinDLL('kernel32',use_last_error=True)
 kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
 kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
 kernel.GetProcessTimes.argtypes=[wintypes.HANDLE,*([ctypes.POINTER(wintypes.FILETIME)]*4)]
 kernel.CloseHandle.argtypes=[wintypes.HANDLE]
 handle=kernel.OpenProcess(0x1000,False,int(state['wrapper_pid']))
 if not handle:return ctypes.get_last_error()==5 # Unknown access is not permission to overlap.
 try:
  code=wintypes.DWORD()
  if not kernel.GetExitCodeProcess(handle,ctypes.byref(code)):return True
  if code.value!=259:return False
  created,exited,cpu,system=(wintypes.FILETIME() for _ in range(4))
  if not kernel.GetProcessTimes(handle,ctypes.byref(created),ctypes.byref(exited),ctypes.byref(cpu),ctypes.byref(system)):return True
  epoch=((created.dwHighDateTime<<32)+created.dwLowDateTime)/10_000_000-11644473600
  expected=dt.datetime.fromisoformat(state['wrapper_started_at'].replace('Z','+00:00')).timestamp()
  return abs(epoch-expected)<1
 finally:kernel.CloseHandle(handle)

def pending(root):return [v for v in load(root/'.codex/critical-update-queue.json',{'items':{}})['items'].values() if v.get('status')=='pending']

def retry_time(now=None):
 now=(now or dt.datetime.now(dt.timezone.utc)).astimezone(ZONE)
 for days in (0,1):
  for hour in (4,19):
   slot=dt.datetime.combine(now.date()+dt.timedelta(days=days),dt.time(hour),ZONE)
   if slot>now:return {'next_attempt':slot.isoformat()}

def status(root,now=None,activity=None):
 now=now or dt.datetime.now(dt.timezone.utc);local=now.astimezone(ZONE);items=pending(root)
 activity=activity if activity is not None else (full_activity(root) if items else {'known':True,'active':False,'reason':'empty_queue'})
 state=load(root/'.codex/critical-worker-state.json',{})
 result={'pending':len(items),'event_ids':[v['event_id'] for v in items[:8]],'scope':SCOPE,'model_called':False,'full_agent':activity,'critical_worker_active':worker_alive(state),'ready':False,'reason':'empty'}
 if not items:return result
 if (root/'.codex/project-run.lock').exists():return {**result,'reason':'writer_busy'}
 if activity['active']:return {**result,'reason':'full_agent_active_or_unknown'}
 if result['critical_worker_active']:return {**result,'reason':'critical_worker_active'}
 retry=state.get('next_attempt')
 if retry and dt.datetime.fromisoformat(retry)>now:return {**result,'reason':'retry_cooldown'}
 phase=full.inspect(root,now)['phase']
 if local.weekday()<5 and (1<=local.hour<7 or local.hour==7 and local.minute<30) and phase!='complete':
  return {**result,'reason':'full_recovery_priority','full_phase':phase}
 return {**result,'ready':True,'reason':'critical_signals','full_phase':phase}

def protected(html):
 result=full.excluded_fingerprints(html);decoder=json.JSONDecoder()
 for name in ['FATCA_CARDS','RESTRICTED_ENCRYPTED']:
  match=re.search(r'^(?:let|const|var)\s+'+name+r'\s*=\s*',html,re.M)
  if not match:raise ValueError('Protected declaration missing')
  _,end=decoder.raw_decode(html,match.end());result[name]=full.sha(html[match.end():end].encode())
 return result

def map_cut(html):
 m=re.search(r'^(?:let|const|var)\s+MAP_META\s*=\s*',html,re.M)
 if not m:raise ValueError('MAP_META missing')
 return json.JSONDecoder().raw_decode(html,m.end())[0]['cut']

def capture(root,path):
 full.assert_writer(root)
 if path.exists():
  prior=load(path,{})
  if prior.get('schema')!='cm21-critical-baseline/1' or not prior.get('protected_fingerprints'):raise ValueError('Invalid saved critical baseline')
  return {'captured':True,'existing_baseline_preserved':True}
 html=(root/'repo-remote/index.html').read_text(encoding='utf-8');journal=root/'.codex/daily-release-review.json'
 value={'schema':'cm21-critical-baseline/1','created_at':dt.datetime.now(ZONE).isoformat(),'html_sha256':full.sha((root/'repo-remote/index.html').read_bytes()),'cut':map_cut(html),'protected_fingerprints':protected(html),'excluded_fingerprints':full.excluded_fingerprints(html),'full_journal':load(journal,{}),'full_journal_sha256':full.sha(journal.read_bytes()) if journal.exists() else None}
 path.parent.mkdir(parents=True,exist_ok=True);atomic(path,value)
 return {'captured':True,'cut':value['cut']}

def resolve(root,ids,outcome,basis,source=None):
 full.assert_writer(root)
 if outcome not in ('excluded','already_covered','deferred'):raise ValueError('Published events require record with real publication proof')
 if len(basis)<20:raise ValueError('A substantive decision is required')
 if outcome=='already_covered' and not (source or '').startswith(('http://','https://')):raise ValueError('Covered event needs its public primary reference')
 with queue_lock(root):
  path=root/'.codex/critical-update-queue.json';queue=load(path,{'items':{}})
  for event in ids:
   if event not in queue['items']:raise ValueError('Unknown critical event')
   queue['items'][event].update(status='pending' if outcome=='deferred' else outcome,decision=outcome,basis=basis,primary_source=source,checked_at=dt.datetime.now(ZONE).isoformat())
  atomic(path,queue)
 return {'resolved':len(ids),'outcome':outcome}

def validate_scope(baseline,html):
 if map_cut(html)!=baseline['cut']:raise ValueError('A quick update must not advance the full-audit cut')
 if protected(html)!=baseline['protected_fingerprints']:raise ValueError('Quick scope changed FATCA, private data, events or workplace')

def validate_evidence(root,evidence):
 media=('reuters.com','reutersagency.com','bbc.co.uk','bbc.com','ft.com','theguardian.com','interfax.ru','rbc.ru','tass.ru','kommersant.ru','news.google.com','bloomberg.com','apnews.com')
 if not evidence:raise ValueError('Primary evidence is missing')
 for e in evidence:
  if not (e.get('source_is_primary') is True and e.get('url','').startswith(('https://','http://')) and re.fullmatch('[a-f0-9]{64}',e.get('document_sha256','')) and len(e.get('basis',''))>=20 and e.get('issuing_authority') and e.get('location')):raise ValueError('Primary text, authority, location and SHA/basis are required')
  host=urllib.parse.urlsplit(e['url']).hostname or ''
  if any(host==m or host.endswith('.'+m) for m in media):raise ValueError('A media report is not a primary legal document')
  path=safe_path(root,e.get('document_path',''))
  if not (path.is_relative_to(root/'.codex/evidence') or path.is_relative_to(root/'outputs')) or not path.is_file() or full.sha(path.read_bytes())!=e['document_sha256']:raise ValueError('Primary document bytes must match a local public evidence file')

def record(root,baseline_path,audit_path,proof_path):
 full.assert_writer(root);baseline=load(baseline_path,{});audit=load(audit_path,{});proof=load(proof_path,{})
 if full_activity(root)['active']:raise ValueError('Full agent active or unknown; preserve pending')
 html_bytes=(root/'repo-remote/index.html').read_bytes();html=html_bytes.decode('utf-8');digest=full.sha(html_bytes)
 validate_scope(baseline,html)
 if audit.get('critical_substantive_review_complete') is not True or not audit.get('reviewed_scope') or not set(audit['reviewed_scope'])<=set(SCOPE):raise ValueError('Real scoped critical review required')
 validate_evidence(root,audit.get('primary_evidence',[]))
 att=load(root/'repo-remote/validation-attestation.json',{})
 if att.get('html_sha256')!=digest or not all(att.get(k) is True for k in ['secure_map','private_smoke','visual']):raise ValueError('Exact current technical attestation missing')
 if not full.proof_valid(proof,digest):raise ValueError('Both workflows and five public files must succeed')
 ids=audit.get('event_ids',[])
 if not ids or not set(ids)<={v['event_id'] for v in pending(root)}:raise ValueError('Review must bind to actual pending signals')
 journal_path=root/'.codex/daily-release-review.json';journal=load(journal_path,{})
 journal_changed=(full.sha(journal_path.read_bytes()) if journal_path.exists() else None)!=baseline.get('full_journal_sha256')
 already_refreshed=False
 if journal_changed and journal.get('status')=='complete' and journal.get('html_sha256')==digest and journal.get('proof_path')==str(proof_path.relative_to(root)):
  existing=load(safe_path(root,journal['audit_path']),{})
  already_refreshed=any(x.get('audit_sha256')==full.sha(audit_path.read_bytes()) for x in existing.get('critical_supplements',[]))
 if journal_changed and not already_refreshed:raise ValueError('Full release changed during quick review; rebase without overwriting it')
 day=dt.datetime.now(ZONE).date();refreshed=already_refreshed
 if journal.get('status')=='complete' and not already_refreshed:
  full_audit_path=safe_path(root,journal['audit_path']);full_audit=load(full_audit_path,{})
  if full.audit_valid(full_audit,day) and full.private_valid(load(root/'.codex/restricted-daily-review.json',{}),day):
   full_audit.setdefault('critical_supplements',[]).append({'reviewed_at':dt.datetime.now(ZONE).isoformat(),'scope':audit['reviewed_scope'],'audit_path':str(audit_path.relative_to(root)),'audit_sha256':full.sha(audit_path.read_bytes()),'html_sha256':digest})
   atomic(full_audit_path,full_audit)
   # Same-day seven-section audit remains true; only its proven public successor
   # changes. The original completion time/private daily journal are not forged.
   full.record(root,full_audit_path,proof_path,baseline_path);refreshed=True
 if not refreshed:full.remote_proof(digest) # Weekend/unfinished full cycle is not certified.
 receipt={'schema':'cm21-critical-receipt/1','published_at':dt.datetime.now(ZONE).isoformat(),'event_ids':ids,'full_cut':baseline['cut'],'html_sha256':digest,'previous_html_sha256':baseline['html_sha256'],'audit_path':str(audit_path.relative_to(root)),'proof_path':str(proof_path.relative_to(root)),'same_day_full_record_refreshed':refreshed,'protected_fingerprints':baseline['protected_fingerprints']}
 with queue_lock(root):
  path=root/'.codex/critical-update-queue.json';queue=load(path,{'items':{}})
  for event in ids:queue['items'][event].update(status='updated',receipt=receipt)
  atomic(path,queue)
 atomic(audit_path.with_name('critical-receipt.json'),receipt)
 return {'recorded':True,'events':len(ids),'same_day_full_record_refreshed':refreshed,'full_cut_advanced':False}

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);sub=p.add_subparsers(dest='command',required=True)
 sub.add_parser('status')
 sub.add_parser('retry-time')
 c=sub.add_parser('capture');c.add_argument('--out',required=True)
 c=sub.add_parser('resolve');c.add_argument('--id',action='append',required=True);c.add_argument('--outcome',required=True);c.add_argument('--basis',required=True);c.add_argument('--source')
 c=sub.add_parser('record');c.add_argument('--baseline',required=True);c.add_argument('--audit',required=True);c.add_argument('--proof',required=True)
 a=p.parse_args();root=a.root.resolve()
 if a.command=='status':result=status(root)
 elif a.command=='retry-time':result=retry_time()
 elif a.command=='capture':result=capture(root,safe_path(root,a.out))
 elif a.command=='resolve':result=resolve(root,a.id,a.outcome,a.basis,a.source)
 else:result=record(root,safe_path(root,a.baseline),safe_path(root,a.audit),safe_path(root,a.proof))
 print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':main()
