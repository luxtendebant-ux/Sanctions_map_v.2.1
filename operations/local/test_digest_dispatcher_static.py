"""Static safety contract for the Windows digest launcher."""
from pathlib import Path
import unittest

SCRIPT = Path(__file__).with_name('digest-dispatcher.ps1')

class DispatcherContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = SCRIPT.read_text(encoding='utf-8-sig')

    def test_dispatcher_defers_to_existing_writer(self):
        self.assertIn("Test-Path -LiteralPath (Join-Path $PSScriptRoot 'project-run.lock')", self.text)

    def test_worker_must_use_bounded_run_wrapper(self):
        self.assertIn('project-lock.ps1 -Action Run', self.text)
        self.assertNotIn('project-lock.ps1 -Action Acquire', self.text)

    def test_queue_is_retried_after_incomplete_worker(self):
        self.assertIn('digest-dispatch-retry.json', self.text)
        self.assertIn('queue retained', self.text)

    def test_launcher_is_windows_powershell_51_parse_safe(self):
        self.assertTrue(self.text.isascii())

if __name__ == '__main__':
    unittest.main()
