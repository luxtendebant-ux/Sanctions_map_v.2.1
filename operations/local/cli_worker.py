"""Bounded CLI worker; no transcript files and no native stderr in PowerShell's error stream."""
import argparse
import base64
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

def load(p):
    try:return json.loads(p.read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):return {}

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

def run(root,executable,prompt,model='gpt-6.1-sol',effort='medium',timeout=6900):
    command=[executable,'exec','--ephemeral','--skip-git-repo-check','-C',str(root),'--sandbox','danger-full-access','-c','approval_policy="never"','-c','model_reasoning_effort="'+effort+'"','-m',model,prompt]
    proc=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    started=time.monotonic();timed_out=False
    while proc.poll() is None:
        if time.monotonic()-started>timeout and safe_stop(root,proc.pid,os.environ.copy(),executable,os.getpid()):timed_out=True;break
        time.sleep(2)
    proc.wait();return {'exit_code':proc.returncode,'timed_out':timed_out,'worker_pid':proc.pid,'transcript_saved':False}

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);ap.add_argument('--executable',required=True);ap.add_argument('--prompt-base64',required=True);ap.add_argument('--timeout',type=int,default=6900);a=ap.parse_args()
    if not 60<=a.timeout<=6900:ap.error('Worker timeout must be between 60 and 6900 seconds')
    try:result=run(a.root.resolve(),a.executable,base64.b64decode(a.prompt_base64,validate=True).decode('utf-8'),timeout=a.timeout)
    except Exception as error:result={'exit_code':1,'timed_out':False,'error_type':type(error).__name__,'transcript_saved':False}
    print(json.dumps(result))

if __name__=='__main__':main()
