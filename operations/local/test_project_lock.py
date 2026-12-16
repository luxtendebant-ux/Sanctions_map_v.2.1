"""Exercise the Windows writer lease in isolated temp directories, without map data."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

SCRIPT=Path(__file__).with_name('project-lock.ps1')
PWSH=shutil.which('pwsh')

@unittest.skipUnless(PWSH, 'PowerShell 7 required')
class LeaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='cm21-lease-test-')
        self.addCleanup(self.tmp.cleanup)
        self.lock=Path(self.tmp.name)/'project-run.lock'

    def call(self,action,owner='test-owner',*extra):
        return subprocess.run([PWSH,'-NoProfile','-File',str(SCRIPT),'-Action',action,
            '-Owner',owner,'-LockPath',str(self.lock),*extra],capture_output=True,text=True,timeout=20)

    def test_acquire_assert_release(self):
        self.assertEqual(self.call('Acquire').returncode,0)
        self.assertTrue(json.loads(self.lock.read_text())['lease_id'])
        self.assertEqual(self.call('Assert').returncode,0)
        self.assertEqual(self.call('Release').returncode,0)
        self.assertFalse(self.lock.exists())

    def test_foreign_owner_cannot_acquire_or_release(self):
        self.assertEqual(self.call('Acquire').returncode,0)
        before=self.lock.read_bytes()
        self.assertNotEqual(self.call('Acquire','other').returncode,0)
        self.assertNotEqual(self.call('Release','other').returncode,0)
        self.assertEqual(before,self.lock.read_bytes())

    def test_stale_legacy_lease_is_not_reclaimed(self):
        self.lock.write_text(json.dumps({'owner':'legacy','started_at':'2000-01-01T00:00:00Z'}))
        self.assertNotEqual(self.call('Acquire').returncode,0)
        self.assertEqual(json.loads(self.lock.read_text())['owner'],'legacy')

    def test_wrong_token_cannot_release(self):
        self.assertEqual(self.call('Acquire').returncode,0)
        self.assertNotEqual(self.call('Release','test-owner','-LeaseId','wrong').returncode,0)
        self.assertTrue(self.lock.exists())

    def test_malformed_lease_blocks_without_rewriting(self):
        self.lock.write_text('broken')
        self.assertNotEqual(self.call('Status').returncode,0)
        self.assertNotEqual(self.call('Acquire').returncode,0)
        self.assertEqual(self.lock.read_text(),'broken')

    def test_command_failure_releases_lease_and_preserves_exit_code(self):
        child=Path(self.tmp.name)/'child.py'
        child.write_text('import os,sys\nassert os.environ["CM21_LEASE_OWNER"] == "test-owner"\nsys.exit(23)\n')
        result=self.call('Run','test-owner','-Executable',sys.executable,'-CommandArgsJson',json.dumps([str(child)]))
        self.assertEqual(result.returncode,23,result.stderr)
        self.assertFalse(self.lock.exists())

    def test_invalid_command_does_not_create_lease(self):
        self.assertNotEqual(self.call('Run','test-owner','-Executable','cm21-nonexistent-exe').returncode,0)
        self.assertFalse(self.lock.exists())

    def test_status_is_read_only(self):
        self.assertFalse(json.loads(self.call('Status').stdout)['locked'])
        self.assertFalse(self.lock.exists())

    def test_concurrent_acquirers_have_exactly_one_winner(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda i:self.call('Acquire',f'writer-{i}'),range(4)))
        self.assertEqual(sum(r.returncode==0 for r in results),1)
        winner=json.loads(self.lock.read_text())['owner']
        self.assertEqual(self.call('Release',winner).returncode,0)

    def test_empty_lease_is_preserved_until_operator_repairs_it(self):
        self.lock.touch()
        self.assertNotEqual(self.call('Acquire').returncode,0)
        self.assertEqual(self.lock.read_bytes(),b'')

    def test_published_lease_is_always_complete_json(self):
        from threading import Event, Thread
        import time
        done=Event();invalid=[]
        def observe():
            while not done.is_set():
                try:
                    value=json.loads(self.lock.read_text())
                    if not value.get('owner') or not value.get('lease_id'):invalid.append('incomplete')
                except FileNotFoundError:pass
                except PermissionError:pass
                except ValueError:invalid.append('invalid JSON')
                time.sleep(.001)
        thread=Thread(target=observe);thread.start()
        try:
            for i in range(5):
                self.assertEqual(self.call('Acquire',f'atomic-{i}').returncode,0)
                self.assertEqual(self.call('Release',f'atomic-{i}').returncode,0)
        finally:done.set();thread.join()
        self.assertFalse(invalid,invalid[:5])
        self.assertFalse(list(self.lock.parent.glob('*.tmp')))

if __name__=='__main__':
    unittest.main()
