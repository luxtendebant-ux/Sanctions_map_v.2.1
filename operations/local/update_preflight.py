"""Read-only preflight for the weekday release; no network, keys or model calls."""
import argparse
import datetime as dt
import json
from pathlib import Path
import shutil
import subprocess
import tomllib
from zoneinfo import ZoneInfo

RULE='FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=1;BYMINUTE=0'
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

def active_full_automation(root):
    path=root/'.codex/full-update-automation.json'
    if not path.exists():return '2-1'
    value=json.loads(path.read_text(encoding='utf-8-sig'))
    aid=value.get('automation_id')
    if not isinstance(aid,str) or not aid.strip():raise ValueError('Invalid active full automation ID')
    return aid

def inspect(root,codex_home,owner=None,now=None):
    now=now or dt.datetime.now(dt.timezone.utc)
    issues=[]
    schedules=project_automations(root,codex_home)
    active=active_full_automation(root)
    expected=EXPECTED_AUTOMATIONS|{active}
    for aid in dict.fromkeys([active,'2-1','weekday-compliance-map-update','automation-2']):
        schedule=schedules.get(aid)
        if not schedule:
            if aid==active:issues.append('missing_automation:'+aid)
            continue # Retired duplicate definitions may be deleted by the operator.
        if aid==active:
            if schedule.get('status')!='ACTIVE' or schedule.get('rrule')!=RULE:
                issues.append('weekday_0100_schedule_mismatch')
        elif schedule.get('status')!='PAUSED':
            issues.append('duplicate_model_schedule_active:'+aid)
    for aid,schedule in schedules.items():
        if aid not in expected and schedule.get('status')=='ACTIVE':
            issues.append('unexpected_project_automation_active:'+aid)
    operator=schedules.get('2-1-3',{})
    if operator and (operator.get('status')!='ACTIVE' or operator.get('rrule')!='FREQ=WEEKLY;BYDAY=MO;BYHOUR=9;BYMINUTE=15'):
        issues.append('weekly_operator_queue_schedule_mismatch')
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
            'legal_review_performed':False,'automatic_lease_reclaim':False}

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path(__file__).resolve().parent.parent)
    p.add_argument('--codex-home',type=Path,default=Path.home()/'.codex')
    p.add_argument('--owner')
    a=p.parse_args();result=inspect(a.root,a.codex_home,a.owner)
    print(json.dumps(result,ensure_ascii=False))
    raise SystemExit(0 if result['ready'] else 2)
