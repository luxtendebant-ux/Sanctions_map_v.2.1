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


    def test_invalid_empty_lease_is_visible_and_never_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/".codex").mkdir()
            path=root/".codex/project-run.lock";path.touch()
            with mock.patch.object(recovery.full,"inspect",side_effect=AssertionError("must report corruption first")):
                result=recovery.status(root)
            self.assertEqual(result["reason"],"invalid_project_lease")
            self.assertTrue(result["operator_repair_required"])
            self.assertEqual(path.read_bytes(),b"")

    def test_valid_existing_lease_is_busy_and_not_reclaimed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/".codex").mkdir()
            path=root/".codex/project-run.lock"
            path.write_text(json.dumps({"owner":"real-writer","started_at":"2026-12-16T00:00:00Z"}))
            self.assertEqual(recovery.lease_health(root),{"busy":True,"valid":True})

@unittest.skipUnless(os.name=="nt","Windows launcher")
class NativeLauncherTests(unittest.TestCase):
    def test_native_activation_plan_contains_one_am_on_weekdays(self):
        import subprocess
        ps=str(Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe")
        script=Path(__file__).with_name("install-full-recovery-task.ps1")
        with tempfile.TemporaryDirectory() as tmp:
            p=subprocess.run([ps,"-NoProfile","-ExecutionPolicy","Bypass","-File",str(script),"-ProjectRoot",tmp,"-ProbeOnly"],capture_output=True,timeout=30)
        self.assertEqual(p.returncode,0,p.stderr.decode(errors="replace"))
        plan=json.loads(p.stdout.decode("utf-8-sig"))
        self.assertEqual(plan["weekdays"],["01:00"])
        self.assertEqual(plan["retry_interval_minutes"],5)
        self.assertEqual(plan["retry_until"],"verified_remote_gate_complete")
        self.assertFalse(plan["duplicates_allowed"])

    def test_no_model_for_completed_gate_and_one_launch_for_incomplete_gate(self):
        import shutil,subprocess
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);base=root/".codex";base.mkdir()
            (base/"full-update-recovery.ps1").write_text(Path(__file__).with_name("full-update-recovery.ps1").read_text().replace("Local\\CM21DigestDispatcher","Local\\CM21Fixture-"+root.name),encoding="utf-8")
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


@unittest.skipUnless(os.name=="nt","Windows launcher regressions")
class NativeFailureRegressionTests(unittest.TestCase):
    def fixture(self):
        import sys
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        root=Path(temp.name);base=root/".codex";base.mkdir()
        mutex=r"Local\CM21Regression-"+root.name
        script=Path(__file__).with_name("full-update-recovery.ps1").read_text()
        (base/"full-update-recovery.ps1").write_text(script.replace(r"Local\CM21DigestDispatcher",mutex),encoding="utf-8")
        (base/"runtime-paths.json").write_text(json.dumps({"python":sys.executable}))
        stub="""import json,pathlib,sys
p=pathlib.Path(__file__).parent
if '--desktop-activity' in sys.argv:r={'known':True,'active':False}
elif '--run-worker' in sys.argv:
 (p/'called').touch()
 r={'exit_code':0,'timed_out':False,'activity_counts':{'turns_completed':1}}
else:r={'ready':True,'reason':'incomplete_release_without_worker','gate_phase':'publication'}
print(json.dumps(r))
"""
        (base/"full_update_recovery.py").write_text(stub)
        return root,base,mutex
    def launch(self,base):
        import subprocess
        ps=str(Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe")
        return subprocess.run([ps,"-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass","-File",str(base/"full-update-recovery.ps1")],capture_output=True,timeout=30)
    def test_exit_zero_worker_with_incomplete_gate_requires_retry(self):
        root,base,mutex=self.fixture()
        result=self.launch(base)
        self.assertNotEqual(result.returncode,0)
        self.assertTrue((base/"called").exists())
        health=json.loads((base/"full-update-recovery-health.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(health["reason"],"worker_incomplete")
        state=json.loads((base/"full-update-native-state.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(state["phase"],"pending_recovery")
        self.assertTrue(state["checkpoint_preserved"])
    def test_busy_dispatcher_is_visible_and_never_calls_worker(self):
        import subprocess
        root,base,mutex=self.fixture()
        ps=str(Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe")
        cmd="$m=[Threading.Mutex]::new($false,'"+mutex+"');$null=$m.WaitOne();Write-Output held;[Console]::Out.Flush();Start-Sleep -Seconds 30"
        holder=subprocess.Popen([ps,"-NoProfile","-Command",cmd],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(),"held")
            result=self.launch(base)
            self.assertNotEqual(result.returncode,0)
            self.assertFalse((base/"called").exists())
            health=json.loads((base/"full-update-recovery-health.json").read_text(encoding="utf-8-sig"))
            self.assertEqual(health["reason"],"dispatcher_busy")
            self.assertFalse(health["model_called"])
        finally:
            holder.terminate();holder.wait(timeout=10);holder.stdout.close()

if __name__=="__main__":unittest.main()
