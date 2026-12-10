"""Read-only preflight for the weekday release; no network, keys or model calls."""
import argparse
import datetime as dt
import json
import re
from pathlib import Path
import shutil
import subprocess
import tomllib
from zoneinfo import ZoneInfo

RULE='FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=1,4,7;BYMINUTE=0'
ZONE=ZoneInfo('Europe/Amsterdam')
EXPECTED_AUTOMATIONS={'2-1','weekday-compliance-map-update','automation-2','2-1-3'}

def next_nominal(now):
    local=now.astimezone(ZONE)
    day=local.date()
    while True:
        candidate=dt.datetime.combine(day,dt.time(1),ZONE)
        if candidate>local and candidate.weekday()<5:
            return candidate
        day+=dt.timedelta(days=1)

def project_automations(root,codex_home):
    root_key=str(root.resolve()).casefold()
    schedules={}
    automation_root=codex_home/'automations'
    if not automation_root.exists():
        return schedules
    for path in sorted(automation_root.glob('*/automation.toml')):
        try:
            data=tomllib.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError,tomllib.TOMLDecodeError):
            continue
        cwd_keys={str(Path(value).resolve()).casefold() for value in data.get('cwds',[])}
        if root_key not in cwd_keys:
            continue
        aid=str(data.get('id') or path.parent.name)
        schedules[aid]={'status':data.get('status'),'rrule':data.get('rrule')}
    return schedules

def resolve_runtime(runtime,key):
    configured=runtime.get(key)
    if configured and Path(configured).is_file():
        return configured
    discovered=shutil.which(key)
    return discovered if discovered and Path(discovered).is_file() else None


def native_spec_valid(task,slots,days):
    return bool(task.get('enabled') and task.get('wake') and task.get('start_when_available') and task.get('action_valid') and sorted(task.get('slots',[]))==sorted(slots) and task.get('days')==[days]*len(slots) and not task.get('fixed_offset'))

def normalize_native_rows(rows,root):
    for r in rows:
        boundaries=r.pop('boundaries',[])
        r['fixed_offset']=any(re.search(r'(Z|[+-]\d\d:\d\d)$',x or '') for x in boundaries)
        r['slots']=[x[11:16] for x in boundaries if x]
        args=r.pop('arguments','').replace('\\','/').casefold()
        expected_kind='--kind full' if r['name']=='CM21-Full-Update-2-1' else '--kind operator'
        r['action_valid']='full_update_runner.py' in args and str(root).replace('\\','/').casefold() in args and expected_kind in args
    return {r['name']:r for r in rows}

def read_native_tasks(root):
    ps=Path('C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe')
    if not ps.is_file():return {}
    script="@('CM21-Full-Update-2-1','CM21-Operator-Queue-2-1-3')|ForEach-Object {$t=Get-ScheduledTask -TaskName $_ -ErrorAction SilentlyContinue;if($t){$i=$t|Get-ScheduledTaskInfo;[pscustomobject]@{name=$t.TaskName;enabled=$t.Settings.Enabled;wake=$t.Settings.WakeToRun;start_when_available=$t.Settings.StartWhenAvailable;state=[string]$t.State;next=$i.NextRunTime.ToString('o');boundaries=@($t.Triggers|ForEach-Object {$_.StartBoundary});days=@($t.Triggers|ForEach-Object {[int]$_.DaysOfWeek});arguments=[string]$t.Actions.Arguments}}}|ConvertTo-Json -Compress"
    try:
        result=subprocess.run([str(ps),'-NoProfile','-Command',script],capture_output=True,text=True,timeout=15,check=True)
        rows=json.loads(result.stdout);rows=rows if isinstance(rows,list) else [rows]
        return normalize_native_rows(rows,root)
    except (OSError,ValueError,subprocess.SubprocessError):return {}

def inspect(root,codex_home,owner=None,now=None):
    now=now or dt.datetime.now(dt.timezone.utc)
    issues=[]
    schedules=project_automations(root,codex_home)
    for aid in ['2-1','weekday-compliance-map-update','automation-2']:
        schedule=schedules.get(aid)
        if not schedule:
            issues.append('missing_automation:'+aid);continue
        if aid=='2-1':
            if schedule.get('status')!='PAUSED' or schedule.get('rrule')!=RULE:
                issues.append('weekday_0100_with_0400_0700_recovery_schedule_mismatch')
        elif schedule.get('status')!='PAUSED':
            issues.append('duplicate_model_schedule_active:'+aid)
    for aid,schedule in schedules.items():
        if aid not in EXPECTED_AUTOMATIONS and schedule.get('status')=='ACTIVE':
            issues.append('unexpected_project_automation_active:'+aid)
    operator=schedules.get('2-1-3',{})
    if operator.get('status')!='PAUSED' or operator.get('rrule')!='FREQ=WEEKLY;BYDAY=MO;BYHOUR=9;BYMINUTE=15':
        issues.append('weekly_operator_queue_schedule_mismatch')
    native=read_native_tasks(root)
    for name,slots in {'CM21-Full-Update-2-1':['01:00','04:00','07:00'],'CM21-Operator-Queue-2-1-3':['09:15']}.items():
        task=native.get(name,{})
        if not native_spec_valid(task,slots,62 if name=='CM21-Full-Update-2-1' else 2):
            issues.append('native_schedule_invalid:'+name)
    lease_path=root/'.codex/project-run.lock'
    try:
        lease=json.loads(lease_path.read_text(encoding='utf-8-sig')) if lease_path.exists() else None
        if lease and lease.get('owner')!=owner:issues.append('project_lease_busy')
    except (ValueError,OSError):
        lease={'owner':'invalid_state'};issues.append('project_lease_invalid')
    runtime_path=root/'.codex/runtime-paths.json'
    runtime=json.loads(runtime_path.read_text(encoding='utf-8-sig')) if runtime_path.exists() else {}
    resolved_runtime={}
    for key in ['python','node','codex','git']:
        resolved_runtime[key]=resolve_runtime(runtime,key)
        if not resolved_runtime[key]:issues.append('runtime_missing:'+key)
    repo=root/'repo-remote'
    try:
        counts=subprocess.run([runtime.get('git','git'),'-C',str(repo),'rev-list','--left-right','--count','HEAD...origin/main'],capture_output=True,text=True,timeout=10,check=True).stdout.split()
        git={'ahead':int(counts[0]),'behind':int(counts[1])}
        if git['behind']:issues.append('git_sync_required')
    except (OSError,ValueError,subprocess.SubprocessError):
        git={'unavailable':True};issues.append('git_state_unavailable')
    return {'schema':'cm21-update-preflight/1','checked_at':now.astimezone(ZONE).isoformat(timespec='seconds'),
            'timezone':'Europe/Amsterdam','next_nominal':next_nominal(now).isoformat(),
            'ready':not issues,'issues':issues,'schedules':schedules,'git':git,
            'runtime_resolved':resolved_runtime,
            'lease_owner':lease.get('owner') if lease else None,
            'native_tasks':native,'legal_review_performed':False,'automatic_lease_reclaim':False}

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path(__file__).resolve().parent.parent)
    p.add_argument('--codex-home',type=Path,default=Path.home()/'.codex')
    p.add_argument('--owner')
    a=p.parse_args();result=inspect(a.root,a.codex_home,a.owner)
    print(json.dumps(result,ensure_ascii=False))
    raise SystemExit(0 if result['ready'] else 2)
