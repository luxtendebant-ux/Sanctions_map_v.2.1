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
        with mock.patch.object(cli_worker.subprocess,'Popen',return_value=proc) as start, mock.patch.object(cli_worker,'WorkerJob'):
            result=cli_worker.run(Path('.'),'fixture-cli','fixture prompt')
        self.assertIn('--json',start.call_args.args[0])
        self.assertEqual(result['activity_counts']['command_executions'],1)
        self.assertEqual(result['activity_counts']['mcp_calls'],1)
        self.assertEqual(result['activity_counts']['turns_completed'],1)
        self.assertNotIn(secret,json.dumps(result))
        self.assertFalse(result['transcript_saved'])


class CustodyReleaseTests(unittest.TestCase):
    def fixture(self,lease):
        import json
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);root=Path(temp.name);(root/'.codex').mkdir()
        path=root/'.codex/project-run.lock';path.write_text(json.dumps(lease))
        return root,path
    def test_foreign_and_legacy_lease_are_never_reclaimed(self):
        from unittest import mock
        for lease in ({'owner':'other','lease_id':'x'},{'owner':'other','lease_id':'x','custody_id':'foreign'}):
            root,path=self.fixture(lease);before=path.read_bytes()
            with mock.patch.object(cli_worker.subprocess,'run') as release:
                self.assertEqual(cli_worker.cleanup_owned_lease(root,'own',{}),'foreign_preserved')
                release.assert_not_called()
            self.assertEqual(path.read_bytes(),before)
    def test_only_exact_delegated_owner_and_token_are_released(self):
        from unittest import mock
        root,path=self.fixture({'owner':'child-writer','lease_id':'exact-token','custody_id':'own'})
        with mock.patch.object(cli_worker,'find_pwsh',return_value='fixture-pwsh'),mock.patch.object(cli_worker.subprocess,'run',return_value=mock.Mock(returncode=0)) as release:
            self.assertEqual(cli_worker.cleanup_owned_lease(root,'own',{}),'released')
        args=release.call_args.args[0]
        self.assertEqual(args[args.index('-Owner')+1],'child-writer')
        self.assertEqual(args[args.index('-LeaseId')+1],'exact-token')
    def test_timeout_remains_bounded_while_preserving_foreign_lease(self):
        import io,json
        from unittest import mock
        root,path=self.fixture({'owner':'foreign','lease_id':'foreign-token'})
        before=path.read_bytes()
        proc=mock.Mock(pid=123,returncode=None)
        proc.poll.return_value=None;proc.stdout=io.BytesIO(b'')
        job=mock.Mock(assigned=True)
        def stopped():
            proc.returncode=1;proc.poll.return_value=1
            return True
        job.close.side_effect=stopped
        with mock.patch.object(cli_worker,'WorkerJob',return_value=job),mock.patch.object(cli_worker.subprocess,'Popen',return_value=proc),mock.patch.object(cli_worker.time,'monotonic',side_effect=[0,100]),mock.patch.object(cli_worker,'safe_stop') as old_stop:
            result=cli_worker.run(root,'inert-cli','inert prompt',timeout=60)
        self.assertTrue(result['timed_out'])
        self.assertEqual(result['lease_cleanup'],'foreign_preserved')
        old_stop.assert_not_called();job.close.assert_called_once()
        self.assertEqual(path.read_bytes(),before)
    def test_error_category_does_not_export_message(self):
        import json
        secret='PRIVATE_FIXTURE_DO_NOT_SAVE'
        event={'type':'turn.failed','error':{'message':'usage limit reached '+secret}}
        category=cli_worker.classify_error(event)
        self.assertEqual(category,'usage_limit');self.assertNotIn(secret,json.dumps(category))

@unittest.skipUnless(os.name=='nt' and shutil.which('pwsh'),'Windows kernel job/lease regression')
class CustodianIntegrationTests(unittest.TestCase):
    def test_failed_cli_orphan_tree_is_stopped_and_own_lease_released(self):
        import json
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'.codex').mkdir()
            shutil.copy2(Path(cli_worker.__file__).with_name('project-lock.ps1'),root/'.codex/project-lock.ps1')
            fixture=root/'fixture.py';pwsh=shutil.which('pwsh')
            fixture.write_text(
                "import json,subprocess,sys,pathlib\n"
                "root=pathlib.Path("+repr(str(root))+")\n"
                "subprocess.run(["+repr(pwsh)+",' -NoProfile'.strip(),'-File',str(root/'.codex/project-lock.ps1'),'-Action','Acquire','-Owner','fixture-owned'],check=True,stdout=subprocess.DEVNULL)\n"
                "child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
                "(root/'child.pid').write_text(str(child.pid))\n"
                "print(json.dumps({'type':'turn.failed','error':{'message':'PRIVATE_FIXTURE_DO_NOT_SAVE'}}),flush=True)\n"
                "sys.exit(1)\n",encoding='utf-8')
            real_popen=subprocess.Popen
            def spawn(args,*a,**kw):
                if '--json' in args:args=[sys.executable,str(fixture)]
                return real_popen(args,*a,**kw)
            with mock.patch.object(cli_worker.subprocess,'Popen',side_effect=spawn):
                result=cli_worker.run(root,sys.executable,'inert fixture',timeout=60)
            self.assertEqual(result['exit_code'],1)
            self.assertEqual(result['lease_cleanup'],'released')
            self.assertEqual(result['activity_counts']['turns_failed'],1)
            self.assertFalse((root/'.codex/project-run.lock').exists())
            self.assertNotIn('PRIVATE_FIXTURE_DO_NOT_SAVE',json.dumps(result))
            pid=int((root/'child.pid').read_text())
            check=subprocess.run([pwsh,'-NoProfile','-Command',"$p=Get-Process -Id "+str(pid)+" -ErrorAction SilentlyContinue;if($p -and -not $p.HasExited){exit 1};exit 0"],capture_output=True,timeout=15)
            self.assertEqual(check.returncode,0)

if __name__=='__main__':unittest.main()
