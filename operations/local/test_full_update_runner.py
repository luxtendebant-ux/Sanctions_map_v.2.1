import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import full_update_runner as runner
from update_preflight import native_spec_valid,normalize_native_rows

class RunnerTests(unittest.TestCase):
    def test_weekly_receipt_requires_id_verification_and_current_week(self):
        now=dt.datetime(2026,12,14,9,15,tzinfo=runner.ZONE)
        v={'week':'2026-W51','status':'sent','gmail_message_id':'fixture','delivery_verified':True}
        self.assertTrue(runner.weekly_done(v,now))
        for k,bad in [('week','2026-W50'),('status','pending'),('gmail_message_id',''),('delivery_verified',False)]:
            self.assertFalse(runner.weekly_done({**v,k:bad},now))
    def test_no_operator_message_outside_monday_slot(self):
        with tempfile.TemporaryDirectory() as tmp:
            for now in [dt.datetime(2026,12,10,9,15,tzinfo=runner.ZONE),dt.datetime(2026,12,14,9,14,tzinfo=runner.ZONE)]:self.assertFalse(runner.due(Path(tmp),'operator',now)['due'])
    def test_monday_operator_work_is_due_until_delivery_is_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'.codex').mkdir();now=dt.datetime(2026,12,14,9,15,tzinfo=runner.ZONE)
            self.assertTrue(runner.due(root,'operator',now)['due'])
            (root/'.codex/operator-queue-state.json').write_text(json.dumps({'week':'2026-W51','status':'sent','gmail_message_id':'fixture','delivery_verified':True}))
            self.assertFalse(runner.due(root,'operator',now)['due'])
    def test_one_worker_lock_prevents_parallel_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'worker.lock'
            with runner.SingleWorker(p) as first:
                self.assertTrue(first)
                with runner.SingleWorker(p) as second:self.assertFalse(second)
            with runner.SingleWorker(p) as after:self.assertTrue(after)
    def test_completed_day_skips_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'.codex').mkdir()
            with mock.patch.object(runner,'due',return_value={'due':False,'phase':'complete'}),mock.patch.object(runner,'resolve_cli') as cli:
                r=runner.execute(root,'full');self.assertEqual(r['status'],'skipped');self.assertFalse(r['model_called']);cli.assert_not_called()
    def test_foreign_writer_defers_without_reclaim_or_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'.codex').mkdir();p=root/'.codex/project-run.lock';p.write_text('{"owner":"foreign"}')
            with mock.patch.object(runner,'resolve_cli') as cli:
                r=runner.execute(root,'full');self.assertEqual(r['status'],'deferred_to_writer');self.assertTrue(p.exists());cli.assert_not_called()
    def test_offset_and_windows_path_are_parsed_from_actual_registration(self):
        def row(boundary,kind='full'):
            return {'name':'CM21-Full-Update-2-1','boundaries':[boundary],'arguments':r'C:\project\.codex\full_update_runner.py --root C:\project --kind '+kind}
        parsed=normalize_native_rows([row('2026-12-10T01:00:00+01:00')],Path('C:/project'))['CM21-Full-Update-2-1']
        self.assertTrue(parsed['fixed_offset']);self.assertTrue(parsed['action_valid'])
        parsed=normalize_native_rows([row('2026-12-10T01:00:00','operator')],Path('C:/project'))['CM21-Full-Update-2-1']
        self.assertFalse(parsed['fixed_offset']);self.assertFalse(parsed['action_valid'])
    def test_floating_local_weekday_schedule_is_required(self):
        good={'enabled':True,'wake':True,'start_when_available':True,'action_valid':True,'slots':['01:00','04:00','07:00'],'days':[62,62,62],'fixed_offset':False}
        self.assertTrue(native_spec_valid(good,['01:00','04:00','07:00'],62))
        for k,bad in [('days',[127,127,127]),('fixed_offset',True),('enabled',False),('action_valid',False),('slots',['02:00','04:00','07:00'])]:self.assertFalse(native_spec_valid({**good,k:bad},['01:00','04:00','07:00'],62))

@unittest.skipUnless(os.name=='nt' and shutil.which('pwsh'),'Windows guarded process stop')
class GuardedStopTests(unittest.TestCase):
    def fixture(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);root=Path(temp.name);(root/'.codex').mkdir()
        shutil.copy2(Path(runner.__file__).with_name('project-lock.ps1'),root/'.codex/project-lock.ps1')
        child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(lambda:child.poll() is None and (child.terminate(),child.wait()))
        return root,child
    def test_timeout_stops_only_owned_tree_and_releases_writer_lease(self):
        root,child=self.fixture()
        self.assertTrue(runner.safe_stop(root,child.pid,os.environ.copy(),sys.executable,os.getpid()))
        child.wait(timeout=10);self.assertFalse((root/'.codex/project-run.lock').exists())
    def test_wrong_parent_never_kills_a_process_or_leaves_a_lease(self):
        root,child=self.fixture()
        self.assertFalse(runner.safe_stop(root,child.pid,os.environ.copy(),sys.executable,os.getpid()+1))
        self.assertIsNone(child.poll());self.assertFalse((root/'.codex/project-run.lock').exists())

if __name__=='__main__':unittest.main()
