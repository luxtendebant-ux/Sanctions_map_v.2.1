"""Read-only preflight for the weekday release; no network, keys or model calls."""
import argparse
import datetime as dt
import json
from pathlib import Path
import subprocess
import tomllib
from zoneinfo import ZoneInfo

RULE='FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=1;BYMINUTE=0'
ZONE=ZoneInfo('Europe/Amsterdam')

def next_nominal(now):
    local=now.astimezone(ZONE)
    day=local.date()
    while True:
        candidate=dt.datetime.combine(day,dt.time(1),ZONE)
        if candidate>local and candidate.weekday()<5:
            return candidate
        day+=dt.timedelta(days=1)

def inspect(root,codex_home,owner=None,now=None):
    now=now or dt.datetime.now(dt.timezone.utc)
    issues=[]
    schedules={}
    for aid in ['2-1','weekday-compliance-map-update','automation-2']:
        path=codex_home/'automations'/aid/'automation.toml'
        if not path.exists():
            issues.append('missing_automation:'+aid);continue
        data=tomllib.loads(path.read_text(encoding='utf-8-sig'))
        schedules[aid]={'status':data.get('status'),'rrule':data.get('rrule')}
        if aid=='2-1':
            if data.get('status')!='ACTIVE' or data.get('rrule')!=RULE:
                issues.append('weekday_0100_schedule_mismatch')
        elif data.get('status')!='PAUSED':
            issues.append('duplicate_model_schedule_active:'+aid)
    lease_path=root/'.codex/project-run.lock'
    try:
        lease=json.loads(lease_path.read_text(encoding='utf-8-sig')) if lease_path.exists() else None
        if lease and lease.get('owner')!=owner:issues.append('project_lease_busy')
    except (ValueError,OSError):
        lease={'owner':'invalid_state'};issues.append('project_lease_invalid')
    runtime_path=root/'.codex/runtime-paths.json'
    runtime=json.loads(runtime_path.read_text(encoding='utf-8-sig')) if runtime_path.exists() else {}
    for key in ['python','node','codex','git']:
        if not runtime.get(key) or not Path(runtime[key]).is_file():issues.append('runtime_missing:'+key)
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
