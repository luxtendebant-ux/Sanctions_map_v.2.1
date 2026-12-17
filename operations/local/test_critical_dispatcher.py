"""Exercise the Windows launcher with inert helpers: no real model or mail."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

@unittest.skipUnless(os.name=='nt','Windows native launcher')
class LauncherTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.root=Path(self.tmp.name);self.base=self.root/'.codex';self.base.mkdir()
  self.ps=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
  (self.base/'critical-dispatcher.ps1').write_text(Path(__file__).with_name('critical-dispatcher.ps1').read_text().replace(r'Local\CM21DigestDispatcher',r'Local\CM21CriticalFixture-'+self.root.name),encoding='utf-8')
  (self.base/'runtime-paths.json').write_text(json.dumps({'python':sys.executable,'codex':sys.executable}))
  (self.base/'critical_update.py').write_text("import json,pathlib\np=pathlib.Path(__file__).parent\nprint(json.dumps({'ready':not (p/'done').exists(),'pending':0 if (p/'done').exists() else 1,'event_ids':['fixture'],'full_agent':{'active':False}}))\n")
  (self.base/'cli_worker.py').write_text("import json,pathlib\np=pathlib.Path(__file__).parent\n(p/'done').write_text('one inert invocation')\nprint(json.dumps({'exit_code':0,'timed_out':False}))\n")
 def run_launcher(self,*args):
  p=subprocess.run([str(self.ps),'-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',str(self.base/'critical-dispatcher.ps1'),'-DrainOnly',*args],capture_output=True,timeout=30)
  self.assertEqual(p.returncode,0,p.stderr.decode(errors='replace'));return p
 def test_dry_run_never_launches_worker(self):
  self.run_launcher('-DryRun');self.assertFalse((self.base/'done').exists())
 def test_one_worker_and_no_relaunch_on_empty(self):
  self.run_launcher();self.assertTrue((self.base/'done').exists())
  state=json.loads((self.base/'critical-worker-state.json').read_text(encoding='utf-8-sig'))
  self.assertEqual(state['phase'],'completed')
  before=(self.base/'critical-worker-state.json').read_bytes();self.run_launcher()
  self.assertEqual(before,(self.base/'critical-worker-state.json').read_bytes())

if __name__=='__main__':unittest.main()
