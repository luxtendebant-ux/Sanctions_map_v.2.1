"""Recover a missed GitHub list refresh without a model or private inputs."""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request

REPO='luxtendebant-ux/Sanctions_map_v.2.1'
WORKFLOW='screen-index.yml'
WORKFLOWS=['screen-index.yml','watchdog.yml']
HEALTH_URL='https://raw.githubusercontent.com/'+REPO+'/main/screen-fetch-status.json'
MAX_AGE=dt.timedelta(minutes=90)
COOLDOWN=dt.timedelta(hours=1)

def load(p):
    try:return json.loads(p.read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):return {}

def stamp(value):
    try:return dt.datetime.fromisoformat(value.replace('Z','+00:00')).astimezone(dt.timezone.utc)
    except (ValueError,TypeError,AttributeError):return None

def decide(health,runs,state,now,writer_busy=False):
    checked=stamp(health.get('checked_at'))
    if checked and dt.timedelta(0)<=now-checked<MAX_AGE:return 'fresh'
    if writer_busy:return 'waiting_for_map_writer'
    requested=stamp(state.get('last_requested_at'))
    if requested and now-requested<COOLDOWN:return 'cooldown'
    if any(r.get('status') in ('queued','in_progress','waiting','requested','pending') for r in runs):return 'waiting_active_workflow'
    return 'dispatch_required'

def credential_api(root,endpoint,method='GET',payload=None):
    # Only the fixed repository/workflow endpoints below may be called.
    allowed=['repos/'+REPO+'/actions/workflows/'+w+suffix for w in WORKFLOWS for suffix in ['/runs?per_page=5','/dispatches']]
    if endpoint not in allowed:raise ValueError('Unexpected endpoint')
    runtime=load(root/'.codex/runtime-paths.json');git=runtime.get('git') or shutil.which('git')
    result=subprocess.run([git,'credential','fill'],input='protocol=https\nhost=github.com\n\n',capture_output=True,text=True,check=True,timeout=20,env={**os.environ,'GIT_TERMINAL_PROMPT':'0','GCM_INTERACTIVE':'never'},creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    credentials=dict(line.split('=',1) for line in result.stdout.splitlines() if '=' in line)
    request=urllib.request.Request('https://api.github.com/'+endpoint,method=method,data=json.dumps(payload).encode() if payload is not None else None,headers={'Authorization':'Bearer '+credentials['password'],'Accept':'application/vnd.github+json','User-Agent':'cm21-ci-heartbeat/1'})
    with urllib.request.urlopen(request,timeout=30) as response:
        raw=response.read(4_000_001)
        if len(raw)>4_000_000:raise ValueError('API response too large')
        return json.loads(raw) if raw else {}

def fetch_health():
    req=urllib.request.Request(HEALTH_URL,headers={'Cache-Control':'no-cache','User-Agent':'cm21-ci-heartbeat/1'})
    with urllib.request.urlopen(req,timeout=15) as response:return json.load(response)

def assert_writer(root):
    lease=load(root/'.codex/project-run.lock')
    if not lease or lease.get('owner')!=os.environ.get('CM21_LEASE_OWNER') or lease.get('lease_id')!=os.environ.get('CM21_LEASE_ID'):raise ValueError('Dispatch requires project-lock.ps1 -Action Run')

def dispatch(root,workflow=WORKFLOW):
    assert_writer(root)
    credential_api(root,'repos/'+REPO+'/actions/workflows/'+workflow+'/dispatches','POST',{'ref':'main'})

def bounded_dispatch(root,workflow=WORKFLOW):
    runtime=load(root/'.codex/runtime-paths.json');node=shutil.which('node') or runtime.get('node');pwsh=shutil.which('pwsh')
    if not pwsh and node:pwsh=str(Path(node).resolve().parents[2]/'native/powershell/pwsh.exe')
    if not pwsh or not Path(pwsh).is_file():raise FileNotFoundError('PowerShell7 runtime unavailable')
    owner='ci-heartbeat-'+str(os.getpid())+'-'+dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d%H%M%S')
    args=[pwsh,'-NoProfile','-File',str(root/'.codex/project-lock.ps1'),'-Action','Run','-Owner',owner,'-Executable',sys.executable,'-CommandArgsJson',json.dumps([str(root/'.codex/ci_heartbeat.py'),'--root',str(root),'--dispatch','--workflow',workflow])]
    result=subprocess.run(args,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    return result.returncode==0

def atomic(p,value):
    temp=p.with_suffix(p.suffix+'.tmp');temp.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');os.replace(temp,p)

def check(root,now=None,fetcher=fetch_health,api=credential_api,dispatcher=bounded_dispatch,allow_dispatch=True,workflow=WORKFLOW):
    now=now or dt.datetime.now(dt.timezone.utc);path=root/'.codex'/('ci-heartbeat-state.json' if workflow==WORKFLOW else 'ci-watchdog-state.json');old=load(path)
    result={'schema':'cm21-ci-heartbeat/1','checked_at':now.isoformat(timespec='seconds'),'last_requested_at':old.get('last_requested_at'),'model_called':False,'private_data_read':False,'workflow':workflow}
    try:
        cached_runs=None
        if workflow==WORKFLOW:health=fetcher()
        else:
            cached_runs=api(root,'repos/'+REPO+'/actions/workflows/'+workflow+'/runs?per_page=5').get('workflow_runs',[])
            latest=next((r for r in cached_runs if r.get('status')=='completed' and r.get('conclusion')=='success'),{})
            health={'checked_at':latest.get('updated_at') or latest.get('created_at')}
        result['list_checked_at']=health.get('checked_at');result['list_unavailable']=health.get('unavailable',[])
        status=decide(health,[],old,now,(root/'.codex/project-run.lock').exists())
        if status=='dispatch_required' and allow_dispatch:
            runs=cached_runs if cached_runs is not None else api(root,'repos/'+REPO+'/actions/workflows/'+workflow+'/runs?per_page=5').get('workflow_runs',[])
            status=decide(health,runs,old,now,(root/'.codex/project-run.lock').exists())
            if status=='dispatch_required':
                if (dispatcher(root) if workflow==WORKFLOW else dispatcher(root,workflow)):status='dispatch_requested';result['last_requested_at']=now.isoformat(timespec='seconds')
                else:status='dispatch_not_confirmed'
        result['status']=status
    except Exception as error:result.update(status='error',error_type=type(error).__name__)
    atomic(path,result);return result

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);ap.add_argument('--dispatch',action='store_true');ap.add_argument('--check-only',action='store_true');ap.add_argument('--workflow',choices=WORKFLOWS,default=WORKFLOW);a=ap.parse_args();root=a.root.resolve()
    if a.dispatch:dispatch(root,a.workflow);print(json.dumps({'dispatched':True}));return
    print(json.dumps(check(root,allow_dispatch=not a.check_only,workflow=a.workflow),ensure_ascii=False))

if __name__=='__main__':main()
