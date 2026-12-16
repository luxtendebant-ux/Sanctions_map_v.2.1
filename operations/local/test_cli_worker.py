import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import cli_worker

PS=Path('C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe')
SCRIPT=Path(__file__).with_name('digest-dispatcher.ps1')

@unittest.skipUnless(os.name=='nt' and PS.exists(),'Windows PowerShell5.1 stream regression')
class PythonJsonTests(unittest.TestCase):
    def invoke(self,body):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);helper=root/'fixture.py';helper.write_text(body,encoding='utf-8')
            text=SCRIPT.read_text(encoding='ascii');fn=text[text.index('function Invoke-PythonJson'):text.index('$mutex =')]
            quote=lambda s:str(s).replace("'","''")
            ps=root/'probe.ps1';ps.write_text("$ErrorActionPreference='Stop'\n$pythonExe='"+quote(sys.executable)+"'\n$projectRoot='"+quote(root)+"'\n"+fn+"\n$x=Invoke-PythonJson -Arguments @('"+quote(helper)+"');$x|ConvertTo-Json -Compress\n",encoding='ascii')
            return subprocess.run([str(PS),'-NoProfile','-ExecutionPolicy','Bypass','-File',str(ps)],capture_output=True,text=True,timeout=20)
    def test_benign_stderr_is_not_a_terminating_native_error(self):
        result=self.invoke('import sys;print("warning fixture",file=sys.stderr);print(\'{"ok":true}\')')
        self.assertEqual(result.returncode,0,result.stderr);self.assertIn('"ok":true',result.stdout.replace(' ',''))
    def test_nonzero_helper_never_exports_diagnostic_stderr(self):
        result=self.invoke('import sys;print("PRIVATE_SECRET_FIXTURE",file=sys.stderr);sys.exit(1)')
        self.assertNotEqual(result.returncode,0);self.assertNotIn('PRIVATE_SECRET_FIXTURE',result.stdout+result.stderr)
    def test_invalid_json_is_not_success(self):
        self.assertNotEqual(self.invoke('print("not json")').returncode,0)

@unittest.skipUnless(os.name=='nt' and shutil.which('pwsh'),'Windows guarded process stop')
class GuardedStopTests(unittest.TestCase):
    def fixture(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);root=Path(temp.name);(root/'.codex').mkdir()
        shutil.copy2(Path(cli_worker.__file__).with_name('project-lock.ps1'),root/'.codex/project-lock.ps1')
        child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(lambda:child.poll() is None and (child.terminate(),child.wait()))
        return root,child
    def test_timeout_stops_only_owned_tree_and_releases_writer_lease(self):
        root,child=self.fixture();self.assertTrue(cli_worker.safe_stop(root,child.pid,os.environ.copy(),sys.executable,os.getpid()));child.wait(timeout=10);self.assertFalse((root/'.codex/project-run.lock').exists())
    def test_wrong_parent_never_kills_a_process_or_leaves_a_lease(self):
        root,child=self.fixture();self.assertFalse(cli_worker.safe_stop(root,child.pid,os.environ.copy(),sys.executable,os.getpid()+1));self.assertIsNone(child.poll());self.assertFalse((root/'.codex/project-run.lock').exists())

class RedactedTelemetryTests(unittest.TestCase):
    def test_worker_counts_tool_activity_without_recording_text(self):
        import io,json
        from unittest import mock
        secret='private test fixture not to be persisted'
        events=[{'type':'item.completed','item':{'type':'command_execution','exit_code':0,'aggregated_output':secret}},
                {'type':'item.completed','item':{'type':'mcp_tool_call','result':secret}},
                {'type':'item.completed','item':{'type':'agent_message','text':secret}},
                {'type':'turn.completed','usage':{'input_tokens':1}}]
        proc=mock.Mock(pid=123,returncode=0)
        proc.poll.return_value=0
        proc.stdout=io.BytesIO(('\n'.join(json.dumps(x) for x in events)+'\n').encode())
        with mock.patch.object(cli_worker.subprocess,'Popen',return_value=proc) as start:
            result=cli_worker.run(Path('.'),'fixture-cli','fixture prompt')
        self.assertIn('--json',start.call_args.args[0])
        self.assertEqual(result['activity_counts']['command_executions'],1)
        self.assertEqual(result['activity_counts']['mcp_calls'],1)
        self.assertEqual(result['activity_counts']['turns_completed'],1)
        self.assertNotIn(secret,json.dumps(result))
        self.assertFalse(result['transcript_saved'])

if __name__=='__main__':unittest.main()
