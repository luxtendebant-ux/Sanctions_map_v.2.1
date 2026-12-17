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
import threading
import collections
import uuid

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


class WorkerJob:
    """Own only this CLI and its descendants; never touch a foreign writer."""
    def __init__(self):
        self.handle=None;self.assigned=False
        if os.name!='nt':return
        import ctypes
        from ctypes import wintypes as W
        self.ctypes=ctypes;self.W=W
        class IO(ctypes.Structure):
            _fields_=[(n,ctypes.c_ulonglong) for n in ('read_ops','write_ops','other_ops','read_bytes','write_bytes','other_bytes')]
        class Basic(ctypes.Structure):
            _fields_=[('process_time',ctypes.c_longlong),('job_time',ctypes.c_longlong),('flags',W.DWORD),('min_ws',ctypes.c_size_t),('max_ws',ctypes.c_size_t),('active_limit',W.DWORD),('affinity',ctypes.c_size_t),('priority',W.DWORD),('scheduling',W.DWORD)]
        class Extended(ctypes.Structure):
            _fields_=[('basic',Basic),('io',IO),('process_memory',ctypes.c_size_t),('job_memory',ctypes.c_size_t),('peak_process',ctypes.c_size_t),('peak_job',ctypes.c_size_t)]
        class Accounting(ctypes.Structure):
            _fields_=[('user',ctypes.c_longlong),('kernel',ctypes.c_longlong),('period_user',ctypes.c_longlong),('period_kernel',ctypes.c_longlong),('faults',W.DWORD),('total',W.DWORD),('active',W.DWORD),('terminated',W.DWORD)]
        self.Accounting=Accounting
        k=ctypes.WinDLL('kernel32',use_last_error=True);self.kernel=k
        k.CreateJobObjectW.argtypes=[ctypes.c_void_p,W.LPCWSTR];k.CreateJobObjectW.restype=W.HANDLE
        k.SetInformationJobObject.argtypes=[W.HANDLE,ctypes.c_int,ctypes.c_void_p,W.DWORD];k.SetInformationJobObject.restype=W.BOOL
        k.AssignProcessToJobObject.argtypes=[W.HANDLE,W.HANDLE];k.AssignProcessToJobObject.restype=W.BOOL
        k.TerminateJobObject.argtypes=[W.HANDLE,W.UINT];k.TerminateJobObject.restype=W.BOOL
        k.QueryInformationJobObject.argtypes=[W.HANDLE,ctypes.c_int,ctypes.c_void_p,W.DWORD,ctypes.c_void_p];k.QueryInformationJobObject.restype=W.BOOL
        k.CloseHandle.argtypes=[W.HANDLE];k.CloseHandle.restype=W.BOOL
        self.handle=k.CreateJobObjectW(None,None)
        if not self.handle:raise ctypes.WinError(ctypes.get_last_error())
        limit=Extended();limit.basic.flags=0x2000 # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k.SetInformationJobObject(self.handle,9,ctypes.byref(limit),ctypes.sizeof(limit)):
            error=ctypes.get_last_error();k.CloseHandle(self.handle);self.handle=None;raise ctypes.WinError(error)
    def attach(self,proc):
        if not self.handle:return
        if not self.kernel.AssignProcessToJobObject(self.handle,self.W.HANDLE(int(proc._handle))):
            raise self.ctypes.WinError(self.ctypes.get_last_error())
        self.assigned=True
    def close(self):
        if not self.handle:return True
        stopped=not self.assigned
        try:
            if self.assigned and self.kernel.TerminateJobObject(self.handle,1223):
                until=time.monotonic()+10
                while time.monotonic()<until:
                    info=self.Accounting()
                    if not self.kernel.QueryInformationJobObject(self.handle,1,self.ctypes.byref(info),self.ctypes.sizeof(info),None):break
                    if info.active==0:stopped=True;break
                    time.sleep(.02)
        finally:
            self.kernel.CloseHandle(self.handle);self.handle=None
        return stopped

def find_pwsh(root,env):
    pwsh=shutil.which('pwsh',path=env.get('PATH'))
    runtime=load(root/'.codex/runtime-paths.json');node=runtime.get('node')
    if not pwsh and node:pwsh=str(Path(node).resolve().parents[2]/'native/powershell/pwsh.exe')
    return pwsh if pwsh and Path(pwsh).is_file() else None

def cleanup_owned_lease(root,custody,env):
    # This is a delegated release of THIS worker's nonce-bound lease, not stale
    # foreign-lock reclamation by age, PID or automation name.
    lease=load(root/'.codex/project-run.lock')
    if not lease:return 'none'
    if lease.get('custody_id')!=custody:return 'foreign_preserved'
    if not lease.get('owner') or not lease.get('lease_id'):return 'invalid_preserved'
    pwsh=find_pwsh(root,env)
    if not pwsh:return 'release_unavailable'
    result=subprocess.run([pwsh,'-NoProfile','-File',str(root/'.codex/project-lock.ps1'),'-Action','Release','-Owner',lease['owner'],'-LeaseId',lease['lease_id']],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=25,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    return 'released' if result.returncode==0 else 'release_failed'

def classify_error(event):
    raw=json.dumps(event,ensure_ascii=False).lower()
    for category,words in [('usage_limit',('usage limit','quota exceeded')),('authentication',('unauthorized','authentication failed')),('context_limit',('context window','context length')),('rate_limit',('rate limit','429')),('network',('connection','timed out','502','503'))]:
        if any(word in raw for word in words):return category
    return 'unclassified_service_error'


def run(root,executable,prompt,model='gpt-6.1-sol',effort='medium',timeout=6900):
    custody=uuid.uuid4().hex;env=os.environ.copy();worker_env=env.copy()
    worker_env.update(CM21_WORKER_CUSTODY_ID=custody,CM21_WORKER_CUSTODIAN_PID=str(os.getpid()))
    command=[executable,'exec','--json','--ephemeral','--skip-git-repo-check','-C',str(root),'--sandbox','danger-full-access','-c','approval_policy="never"','-c','model_reasoning_effort="'+effort+'"','-m',model,prompt]
    job=WorkerJob();proc=None;reader=None;counts=collections.Counter();errors=[];timed_out=False;cleanup='not_started'
    try:
        proc=subprocess.Popen(command,env=worker_env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        job.attach(proc) # Fail closed before any agent tool work if containment fails.
        def consume():
            for line in proc.stdout:
                try:event=json.loads(line)
                except (ValueError,TypeError):continue
                if not isinstance(event,dict):continue
                kind=event.get('type','')
                if kind=='turn.completed':counts['turns_completed']+=1
                if kind=='turn.failed':counts['turns_failed']+=1
                if kind in ('turn.failed','error'):errors.append(classify_error(event))
                if kind=='item.completed':
                    item=event.get('item',{})
                    if not isinstance(item,dict):continue
                    typ=item.get('type')
                    if typ=='command_execution':
                        counts['command_executions']+=1
                        if item.get('exit_code',0):counts['command_failures']+=1
                        if 'Project is locked' in item.get('aggregated_output',''):counts['writer_busy_errors']+=1
                    elif typ=='mcp_tool_call':counts['mcp_calls']+=1
                    elif typ=='agent_message':counts['agent_messages']+=1
        reader=threading.Thread(target=consume,daemon=True);reader.start();started=time.monotonic()
        while proc.poll() is None:
            if time.monotonic()-started>timeout:timed_out=True;break
            time.sleep(2)
        if not timed_out:proc.wait()
    finally:
        if proc is not None and not job.assigned and proc.poll() is None:
            if os.name=='nt':subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            else:proc.kill()
            proc.wait(timeout=10)
        stopped=job.close()
        if proc is not None and proc.poll() is None:proc.wait(timeout=10)
        if reader is not None:reader.join(timeout=10)
        if proc is not None and proc.stdout is not None:proc.stdout.close()
        if stopped:
            try:cleanup=cleanup_owned_lease(root,custody,env)
            except Exception:cleanup='release_failed'
        else:cleanup='children_shutdown_unconfirmed'
    return {'exit_code':proc.returncode or (1 if cleanup not in ('none','released','foreign_preserved') else 0),'timed_out':timed_out,'worker_pid':proc.pid,'transcript_saved':False,'activity_counts':dict(counts),'failure_category':errors[-1] if errors and (proc.returncode or counts.get('turns_failed')) else 'none','lease_cleanup':cleanup}


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);ap.add_argument('--executable',required=True);ap.add_argument('--prompt-base64',required=True);ap.add_argument('--timeout',type=int,default=6900);a=ap.parse_args()
    if not 60<=a.timeout<=6900:ap.error('Worker timeout must be between 60 and 6900 seconds')
    try:result=run(a.root.resolve(),a.executable,base64.b64decode(a.prompt_base64,validate=True).decode('utf-8'),timeout=a.timeout)
    except Exception as error:result={'exit_code':1,'timed_out':False,'error_type':type(error).__name__,'transcript_saved':False}
    print(json.dumps(result))

if __name__=='__main__':main()
