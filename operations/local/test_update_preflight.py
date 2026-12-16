import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from update_preflight import ZONE,RULE,EXPECTED_AUTOMATIONS,next_nominal,project_automations,resolve_runtime,active_full_automation

class CalendarTests(unittest.TestCase):
    def test_replacement_uses_explicit_local_id_and_old_default_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.assertEqual(active_full_automation(root),'2-1')
            (root/'.codex').mkdir()
            (root/'.codex/full-update-automation.json').write_text(json.dumps({'automation_id':'replacement'}),encoding='utf-8')
            self.assertEqual(active_full_automation(root),'replacement')

    def test_invalid_replacement_does_not_silently_allow_another_writer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'.codex').mkdir()
            (root/'.codex/full-update-automation.json').write_text('{}',encoding='utf-8')
            with self.assertRaises(ValueError):active_full_automation(root)

    def test_operator_queue_is_allowed_and_duplicate_full_schedules_stay_separate(self):
        self.assertIn('2-1-3',EXPECTED_AUTOMATIONS)
        self.assertIn('2-1',EXPECTED_AUTOMATIONS)

    def test_single_primary_schedule_starts_only_at_one(self):
        self.assertEqual(RULE,'FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=1;BYMINUTE=0')

    def test_friday_after_release_skips_weekend(self):
        got=next_nominal(dt.datetime(2026,12,4,1,1,tzinfo=ZONE))
        self.assertEqual(got.isoformat(),'2026-12-07T01:00:00+01:00')

    def test_spring_dst_preserves_local_release_hour(self):
        got=next_nominal(dt.datetime(2027,3,26,2,tzinfo=ZONE))
        self.assertEqual(got.isoformat(),'2027-03-29T01:00:00+02:00')

    def test_autumn_dst_preserves_local_release_hour(self):
        got=next_nominal(dt.datetime(2027,10,29,2,tzinfo=ZONE))
        self.assertEqual(got.isoformat(),'2027-11-01T01:00:00+01:00')

    def test_before_release_today_is_due_today(self):
        self.assertEqual(next_nominal(dt.datetime(2026,12,6,23,59,tzinfo=ZONE)).isoformat(),'2026-12-07T01:00:00+01:00')

    def test_after_midnight_still_targets_same_release(self):
        self.assertEqual(next_nominal(dt.datetime(2026,12,7,0,1,tzinfo=ZONE)).isoformat(),'2026-12-07T01:00:00+01:00')

    def test_after_release_rolls_to_next_weekday(self):
        self.assertEqual(next_nominal(dt.datetime(2026,12,7,1,1,tzinfo=ZONE)).isoformat(),'2026-12-08T01:00:00+01:00')

    def test_project_automations_only_returns_matching_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);root=base/'project';other=base/'other';home=base/'home'
            for aid,cwd in [('2-1',root),('unrelated',other)]:
                path=home/'automations'/aid/'automation.toml';path.parent.mkdir(parents=True)
                path.write_text(f'id = {json.dumps(aid)}\nstatus = "ACTIVE"\nrrule = "test"\ncwds = [{json.dumps(str(cwd))}]\n',encoding='utf-8')
            self.assertEqual(set(project_automations(root,home)),{'2-1'})

    def test_project_automations_includes_unexpected_active_schedule(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);root=base/'project';home=base/'home';aid='extra-writer'
            path=home/'automations'/aid/'automation.toml';path.parent.mkdir(parents=True)
            path.write_text(f'id = {json.dumps(aid)}\nstatus = "ACTIVE"\nrrule = "test"\ncwds = [{json.dumps(str(root))}]\n',encoding='utf-8')
            self.assertEqual(project_automations(root,home)[aid]['status'],'ACTIVE')

    def test_runtime_falls_back_to_installed_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            fallback=Path(tmp)/'node.exe';fallback.touch()
            with mock.patch('update_preflight.shutil.which',return_value=str(fallback)):
                self.assertEqual(resolve_runtime({'node':str(Path(tmp)/'removed-node.exe')},'node'),str(fallback))

    def test_deleted_retired_automations_do_not_block_primary(self):
        import update_preflight as preflight
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'.codex').mkdir()
            (root/'.codex/full-update-automation.json').write_text(json.dumps({'automation_id':'primary'}))
            schedules={'primary':{'status':'ACTIVE','rrule':RULE},
                       '2-1-3':{'status':'ACTIVE','rrule':'FREQ=WEEKLY;BYDAY=MO;BYHOUR=9;BYMINUTE=15'}}
            with mock.patch.object(preflight,'project_automations',return_value=schedules), mock.patch.object(preflight,'resolve_runtime',return_value='runtime'), mock.patch.object(preflight.subprocess,'run',return_value=mock.Mock(stdout='0 0')):
                result=preflight.inspect(root,root/'home')
            self.assertTrue(result['ready'],result['issues'])


if __name__=='__main__':unittest.main()
