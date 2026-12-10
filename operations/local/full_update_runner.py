"""Native executor for the existing 2-1 and operator-queue tasks; no writer lease during model work."""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import threading
import tomllib
from zoneinfo import ZoneInfo

ZONE=ZoneInfo('Europe/Amsterdam')
TASKS={'full':'2-1','operator':'2-1-3'}

def load(p):
    try:return json.loads(p.read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):return {}

def atomic(p,v):
    temp=p.with_suffix(p.suffix+'.tmp');temp.write_text(json.dumps(v,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');os.replace(temp,p)

def resolve_cli(root):
    runtime=load(root/'.codex/runtime-paths.json')
    cache=Path.home()/'AppData/Local/OpenAI/Codex/bin'
    current=sorted(cache.glob('*/codex.exe'),key=lambda p:p.stat().st_mtime,reverse=True) if cache.exists() else []
    for value in [*(str(p) for p in current),shutil.which('codex'),runtime.get('codex')]:
        if value and Path(value).is_file():return value
    raise FileNotFoundError('Codex CLI unavailable')

def weekly_done(state,now):
    return state.get('week')==now.strftime('%G-W%V') and state.get('status')=='sent' and bool(state.get('gmail_message_id')) and state.get('delivery_verified') is True

def due(root,kind,now=None):
    now=(now or dt.datetime.now(dt.timezone.utc)).astimezone(ZONE)
    if kind=='full':
        from full_update_gate import inspect
        return inspect(root,now,remote=True)
    if now.weekday()!=0 or (now.hour,now.minute)<(9,15):return {'due':False,'phase':'outside_schedule'}
    if weekly_done(load(root/'.codex/operator-queue-state.json'),now):return {'due':False,'phase':'complete'}
    return {'due':True,'phase':'operator_queue'}

class SingleWorker:
    def __init__(self,path):self.path=path;self.handle=None
    def __enter__(self):
        self.handle=open(self.path,'a+b');self.handle.seek(0,2)
        if not self.handle.tell():self.handle.write(b'0');self.handle.flush()
        self.handle.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(self.handle.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:self.handle.close();self.handle=None;return False
        return True
    def __exit__(self,*args):
        if self.handle:
            self.handle.seek(0)
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(self.handle.fileno(),msvcrt.LK_UNLCK,1)
            else:
                import fcntl
                fcntl.flock(self.handle,fcntl.LOCK_UN)
            self.handle.close()

def child_environment(root):
    env=os.environ.copy();runtime=load(root/'.codex/runtime-paths.json');folders=[]
    for key in ['node','git']:
        value=runtime.get(key)
        if value and Path(value).is_file():folders.append(str(Path(value).parent))
    node=runtime.get('node')
    if node:
        pwsh=Path(node).resolve().parents[2]/'native/powershell'
        if pwsh.is_dir():folders.append(str(pwsh))
    env['PATH']=os.pathsep.join(folders+[env.get('PATH','')]);env['GIT_TERMINAL_PROMPT']='0';env['GCM_INTERACTIVE']='never'
    return env

def safe_stop(root,pid,env,worker_exe,parent_pid):
    # Acquire the writer lease BEFORE killing our own worker tree. An active
    # critical section defers the stop; no foreign lease is removed by age.
    runtime=load(root/'.codex/runtime-paths.json');node=runtime.get('node')
    pwsh=shutil.which('pwsh',path=env.get('PATH'))
    if not pwsh and node:pwsh=str(Path(node).resolve().parents[2]/'native/powershell/pwsh.exe')
    if not pwsh or not Path(pwsh).is_file():return False
    taskkill=str(Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/taskkill.exe')
    quoted=worker_exe.replace("'","''");killer=("$p=Get-CimInstance Win32_Process -Filter 'ProcessId="+str(pid)+"';"
        "if(-not $p){exit 0};if($p.ParentProcessId -ne "+str(parent_pid)+" -or $p.ExecutablePath -ne '"+quoted+"'){exit 2};"
        "& '"+taskkill+"' /PID "+str(pid)+" /T /F;exit $LASTEXITCODE")
    result=subprocess.run([pwsh,'-NoProfile','-File',str(root/'.codex/project-lock.ps1'),'-Action','Run','-Owner','native-timeout-'+str(pid),'-Executable',pwsh,'-CommandArgsJson',json.dumps(['-NoProfile','-Command',killer])],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    return result.returncode==0

def execute(root,kind,probe=False,config_home=None):
    config_home=config_home or Path.home()/'.codex';aid=TASKS[kind];path=root/'.codex'/('native-'+aid+('-probe-health.json' if probe else '-health.json'))
    status={'schema':'cm21-native-task/1','automation_id':aid,'kind':kind,'checked_at':dt.datetime.now(ZONE).isoformat(timespec='seconds'),'probe':probe,'model_called':False,'legal_review_performed':False}
    with SingleWorker(root/'.codex'/('native-'+aid+'.lock')) as held:
        if not held:status['status']='already_running';return status
        if (root/'.codex/project-run.lock').exists():status['status']='deferred_to_writer';atomic(path,status);return status
        phase=due(root,kind)
        if not probe and not phase.get('due'):status.update(status='skipped',phase=phase.get('phase'));atomic(path,status);return status
        cfg=tomllib.loads((config_home/'automations'/aid/'automation.toml').read_text(encoding='utf-8'))
        if probe:
            prompt=('Technical readiness probe only, not a legal audit. Work in '+str(root)+'. Run only python .codex/full_update_gate.py --remote. '
                'Also verify the GitHub connector can read the workflow state for luxtendebant-ux/Sanctions_map_v.2.1 and the Gmail connector can read account profile (not messages) and confirm the account equals the approved sender luxtendebant@gmail.com; gmail_ok must be false for another account. '
                'Never send mail, change files/schedules, read keys/private data, or invoke other jobs. Return a JSON object with marker CM21_NATIVE_PROBE_OK, gate_phase, github_ok and gmail_ok. Do not output email addresses or profile details.')
        else:prompt=('You are the sole native Windows executor for automation '+aid+'. The desktop card is PAUSED intentionally to prevent duplicate execution; its saved prompt/model are the configuration source. '
                'Follow the approved project contract; do not activate the desktop card or spawn another full worker. No writer lease is held by this launcher. '+cfg['prompt'])
        env=child_environment(root);command=[resolve_cli(root),'exec','--ephemeral','--skip-git-repo-check','-C',str(root),'--sandbox','danger-full-access','-c','approval_policy="never"','-c','model_reasoning_effort="'+('low' if probe else cfg.get('reasoning_effort','high'))+'"','-m',cfg['model']]
        if probe:command+=['--json']
        command+=[prompt];status.update(status='running',phase=phase.get('phase'),model_called=True,model=cfg['model']);atomic(path,status)
        # Raw tool transcripts and final prose are never persisted by the launcher.
        proc=subprocess.Popen(command,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE if probe else subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        probe_messages=[]
        def drain():
            for line in iter(proc.stdout.readline,b''):
                try:
                    event=json.loads(line)
                    if event.get('type')=='item.completed' and event.get('item',{}).get('type')=='agent_message':probe_messages[:]=[event['item'].get('text','')[:4096]]
                except (ValueError,TypeError):pass
        reader=threading.Thread(target=drain,daemon=True) if probe else None
        if reader:reader.start()
        status['worker_pid']=proc.pid;atomic(path,status);limit=180 if probe else 10800 if kind=='full' else 1800;started=time.monotonic();timed_out=False
        while proc.poll() is None:
            if time.monotonic()-started>limit:
                if safe_stop(root,proc.pid,env,command[0],os.getpid()):timed_out=True;break
                status.update(status='overrun_waiting_for_writer',checked_at=dt.datetime.now(ZONE).isoformat(timespec='seconds'));atomic(path,status)
            time.sleep(2)
        proc.wait();status.update(exit_code=proc.returncode,finished_at=dt.datetime.now(ZONE).isoformat(timespec='seconds'))
        if probe:
            reader.join(timeout=10)
            text='\n'.join(probe_messages)
            try:
                result=json.loads(text.strip().removeprefix('```json').removesuffix('```').strip())
                status['probe_result']={k:result.get(k) for k in ['marker','gate_phase','github_ok','gmail_ok']}
                ok=result.get('marker')=='CM21_NATIVE_PROBE_OK' and result.get('gate_phase')=='complete' and result.get('github_ok') is True and result.get('gmail_ok') is True
            except ValueError:ok=False
            status['status']='probe_passed' if proc.returncode==0 and ok else 'probe_failed'
        else:
            after=due(root,kind);status['phase']=after.get('phase');status['status']='complete' if proc.returncode==0 and not after.get('due') and after.get('phase')=='complete' else 'timed_out' if timed_out else 'incomplete'
        atomic(path,status);return status

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);ap.add_argument('--kind',choices=TASKS,default='full');ap.add_argument('--probe',action='store_true');a=ap.parse_args();root=a.root.resolve()
    try:result=execute(root,a.kind,a.probe)
    except Exception as error:
        result={'schema':'cm21-native-task/1','status':'error','error_type':type(error).__name__,'checked_at':dt.datetime.now(ZONE).isoformat(timespec='seconds')};atomic(root/'.codex'/('native-'+TASKS[a.kind]+('-probe-health.json' if a.probe else '-health.json')),result)
    print(json.dumps(result,ensure_ascii=False));return 0 if result['status'] in ['skipped','complete','probe_passed','already_running','deferred_to_writer'] else 1

if __name__=='__main__':sys.exit(main())
