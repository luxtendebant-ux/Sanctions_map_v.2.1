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

class StartupContractTests(unittest.TestCase):
    def test_startup_is_probeable_and_does_not_run_a_model(self):
        text=Path(__file__).with_name('prepare-full-update.ps1').read_text(encoding='ascii')
        self.assertIn('[switch]$ProbeOnly',text)
        self.assertIn('-WindowStyle Hidden',text)
        self.assertNotIn('codex exec',text)

if __name__ == '__main__':
    unittest.main()
