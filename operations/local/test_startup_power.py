import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PS=Path('C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe')
SCRIPT=Path(__file__).with_name('prepare-full-update.ps1')

@unittest.skipUnless(os.name=='nt' and PS.exists(),'Windows native awake request')
class StartupPowerTests(unittest.TestCase):
    def run_ps(self,script,*args):
        return subprocess.run([str(PS),'-NoProfile','-ExecutionPolicy','Bypass','-File',str(script),*args],capture_output=True,text=True,timeout=30)
    def test_outside_schedule_before_one_keeps_power_request(self):
        text=SCRIPT.read_text(encoding='ascii');fn=text[text.index('function Test-FullHoldComplete'):text.index('# Hold only')]
        code=fn+"\n@((Test-FullHoldComplete 'outside_schedule' ([DateTimeOffset]'2026-12-11T00:55:00+01:00')),(Test-FullHoldComplete 'audit' ([DateTimeOffset]'2026-12-11T01:00:00+01:00')),(Test-FullHoldComplete 'complete' ([DateTimeOffset]'2026-12-11T01:30:00+01:00')),(Test-FullHoldComplete 'outside_schedule' ([DateTimeOffset]'2026-12-12T00:55:00+01:00')))|ConvertTo-Json -Compress\n"
        with tempfile.TemporaryDirectory() as tmp:
            probe=Path(tmp)/'boundary.ps1';probe.write_text(code,encoding='ascii');result=self.run_ps(probe)
        self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(json.loads(result.stdout),[False,False,True,True])
    def test_probe_acquires_and_releases_native_system_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            probe=Path(tmp)/SCRIPT.name;shutil.copy2(SCRIPT,probe)
            result=self.run_ps(probe,'-ProbeOnly')
            self.assertIn(result.returncode,(0,2),result.stderr)
            health=json.loads((Path(tmp)/'full-update-startup-health.json').read_text(encoding='utf-8-sig'))
            self.assertEqual(result.returncode,0 if health['status']=='ready' else 2)
            self.assertTrue(health['awake_request_verified']);self.assertFalse(health['power_hold_active']);self.assertIn('released_at',health)
            self.assertTrue(health['probe_only']);self.assertFalse(health['legal_review_performed'])
if __name__=='__main__':unittest.main()
