import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import full_update_recovery as recovery
import critical_update

class RecoveryDecisionTests(unittest.TestCase):
    def decide(self, **kw):
        values=dict(gate={"due": True, "phase": "audit"},
                    desktop={"known": True, "active": False}, native={"active": False},
                    scoped={"active": False}, writer_busy=False)
        values.update(kw)
        return recovery.decide(**values)
    def test_completed_release_never_calls_model(self):
        self.assertEqual(self.decide(gate={"due": False, "phase": "complete"})["reason"], "complete")
    def test_weekend_or_before_one_never_launches(self):
        self.assertFalse(self.decide(gate={"due": False, "phase": "outside_schedule"})["ready"])
    def test_archived_empty_placeholder_without_worker_is_recoverable(self):
        self.assertTrue(self.decide()["ready"])
    def test_running_or_unknown_desktop_defers(self):
        for state in ({"known": False, "active": True}, {"known": True, "active": True}):
            self.assertFalse(self.decide(desktop=state)["ready"])
    def test_native_critical_and_writer_prevent_duplicate(self):
        for kw in ({"native": {"active": True}}, {"scoped": {"active": True}}, {"writer_busy": True}):
            self.assertFalse(self.decide(**kw)["ready"])
    def test_all_unfinished_checkpoint_phases_can_resume(self):
        for phase in ("audit", "validation", "publication", "record"):
            self.assertTrue(self.decide(gate={"due": True, "phase": phase})["ready"])
    def test_critical_guard_includes_live_native_full_worker(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(critical_update, "worker_alive", return_value=True):
            result=critical_update.full_activity(Path(tmp))
            self.assertTrue(result["active"]);self.assertEqual(result["reason"], "native_full_worker")
    def test_saved_pause_must_not_be_overridden(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/".codex").mkdir()
            (root/".codex/full-update-automation.json").write_text(json.dumps({"automation_id":"fixture"}))
            home=root/"home";p=home/"automations/fixture";p.mkdir(parents=True)
            (p/"automation.toml").write_text('status="PAUSED"\nprompt="fixture"')
            with self.assertRaises(ValueError):recovery.settings(root,home)
    def test_worker_cannot_be_run_without_native_reservation(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ,{},clear=True):
            with self.assertRaises(ValueError):recovery.run_worker(Path(tmp))

@unittest.skipUnless(os.name=="nt","Windows launcher")
class NativeLauncherTests(unittest.TestCase):
    def test_no_model_for_completed_gate_and_one_launch_for_incomplete_gate(self):
        import shutil,subprocess
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);base=root/".codex";base.mkdir()
            shutil.copyfile(Path(__file__).with_name("full-update-recovery.ps1"),base/"full-update-recovery.ps1")
            (base/"runtime-paths.json").write_text(json.dumps({"python":__import__("sys").executable}))
            stub="""import json,pathlib,sys
p=pathlib.Path(__file__).parent
if '--desktop-activity' in sys.argv:r={'known':True,'active':False}
elif '--run-worker' in sys.argv:
 (p/'done').write_text('one inert invocation')
 r={'exit_code':0,'timed_out':False}
else:r={'ready':(p/'due').exists() and not (p/'done').exists(),'gate_phase':'complete' if (p/'done').exists() or not (p/'due').exists() else 'validation'}
print(json.dumps(r))
"""
            (base/"full_update_recovery.py").write_text(stub)
            ps=str(Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe")
            def launch(*args):
                p=subprocess.run([ps,"-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass","-File",str(base/"full-update-recovery.ps1"),*args],capture_output=True,timeout=40)
                self.assertEqual(p.returncode,0,p.stderr.decode(errors="replace"))
            launch();self.assertFalse((base/"done").exists())
            (base/"due").touch();launch("-DryRun");self.assertFalse((base/"done").exists())
            launch();self.assertTrue((base/"done").exists())
            state=json.loads((base/"full-update-native-state.json").read_text(encoding="utf-8-sig"))
            self.assertEqual(state["phase"],"completed")
            before=(base/"full-update-native-state.json").read_bytes()
            launch();self.assertEqual(before,(base/"full-update-native-state.json").read_bytes())

if __name__=="__main__":unittest.main()
