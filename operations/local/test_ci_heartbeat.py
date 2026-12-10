import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import ci_heartbeat as hb

class HeartbeatTests(unittest.TestCase):
    def setUp(self):
        self.now=dt.datetime(2026,12,10,9,0,tzinfo=dt.timezone.utc)
    def test_fresh_lists_never_trigger_api_or_dispatch(self):
        self.assertEqual(hb.decide({'checked_at':'2026-12-10T08:30:00Z'},[],{},self.now),'fresh')
    def test_missing_or_stale_lists_are_recovered(self):
        for h in [{},{'checked_at':'2026-12-09T22:33:00Z'}]:self.assertEqual(hb.decide(h,[],{},self.now),'dispatch_required')
    def test_existing_writer_is_never_reclaimed(self):
        self.assertEqual(hb.decide({},[],{},self.now,True),'waiting_for_map_writer')
    def test_active_workflow_prevents_duplicate_dispatch(self):
        for status in ['queued','in_progress','waiting','requested','pending']:self.assertEqual(hb.decide({},[{'status':status}],{},self.now),'waiting_active_workflow')
    def test_cooldown_prevents_retry_storm(self):
        self.assertEqual(hb.decide({},[],{'last_requested_at':'2026-12-10T08:30:00Z'},self.now),'cooldown')
    def test_old_failed_workflow_does_not_disable_recovery(self):
        self.assertEqual(hb.decide({},[{'status':'completed','conclusion':'failure'}],{},self.now),'dispatch_required')
    def test_no_current_data_is_fabricated_when_source_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'.codex').mkdir()
            result=hb.check(root,self.now,fetcher=mock.Mock(side_effect=TimeoutError),api=mock.Mock(),dispatcher=mock.Mock())
            self.assertEqual(result['status'],'error');self.assertEqual(result['error_type'],'TimeoutError');self.assertFalse(result['model_called'])
    def test_dispatch_is_confirmed_only_after_success_and_rate_limited(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'.codex').mkdir();api=mock.Mock(return_value={'workflow_runs':[]});dispatch=mock.Mock(return_value=True)
            a=hb.check(root,self.now,fetcher=lambda:{},api=api,dispatcher=dispatch)
            b=hb.check(root,self.now+dt.timedelta(minutes=15),fetcher=lambda:{},api=api,dispatcher=dispatch)
            self.assertEqual(a['status'],'dispatch_requested');self.assertEqual(b['status'],'cooldown');self.assertEqual(dispatch.call_count,1)
    def test_unconfirmed_dispatch_is_not_marked_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'.codex').mkdir()
            result=hb.check(root,self.now,fetcher=lambda:{},api=lambda *a:{'workflow_runs':[]},dispatcher=lambda r:False)
            self.assertEqual(result['status'],'dispatch_not_confirmed');self.assertIsNone(result['last_requested_at'])
    def test_auth_failure_does_not_leak_exception_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'.codex').mkdir()
            result=hb.check(root,self.now,fetcher=lambda:{},api=mock.Mock(side_effect=RuntimeError('sensitive fixture')),dispatcher=mock.Mock())
            self.assertEqual(result['error_type'],'RuntimeError');self.assertNotIn('sensitive',json.dumps(result))
    def test_check_only_never_dispatches_or_reads_credentials(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'.codex').mkdir();api=mock.Mock();dispatch=mock.Mock()
            result=hb.check(root,self.now,fetcher=lambda:{},api=api,dispatcher=dispatch,allow_dispatch=False)
            self.assertEqual(result['status'],'dispatch_required');api.assert_not_called();dispatch.assert_not_called()
    def test_watchdog_is_recovered_independently_of_list_freshness(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'.codex').mkdir();dispatch=mock.Mock(return_value=True)
            api=mock.Mock(return_value={'workflow_runs':[{'status':'completed','conclusion':'success','updated_at':'2026-12-10T05:56:00Z'}]})
            result=hb.check(root,self.now,api=api,dispatcher=dispatch,workflow='watchdog.yml')
            self.assertEqual(result['status'],'dispatch_requested');dispatch.assert_called_once_with(root,'watchdog.yml')
            self.assertTrue((root/'.codex/ci-watchdog-state.json').exists())
    def test_dispatch_requires_exact_live_project_lease(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'.codex').mkdir()
            with mock.patch.dict('os.environ',{},clear=True):
                with self.assertRaises(ValueError):hb.assert_writer(root)

if __name__=='__main__':unittest.main()
