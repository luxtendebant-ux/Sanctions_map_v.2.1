import datetime as dt
import unittest
from update_preflight import ZONE,next_nominal

class CalendarTests(unittest.TestCase):
    def test_friday_after_release_skips_weekend(self):
        got=next_nominal(dt.datetime(2026,12,4,0,1,tzinfo=ZONE))
        self.assertEqual(got.isoformat(),'2026-12-07T00:00:00+01:00')

    def test_spring_dst_preserves_local_midnight(self):
        got=next_nominal(dt.datetime(2027,3,26,2,tzinfo=ZONE))
        self.assertEqual(got.isoformat(),'2027-03-29T00:00:00+02:00')

    def test_autumn_dst_preserves_local_midnight(self):
        got=next_nominal(dt.datetime(2027,10,29,2,tzinfo=ZONE))
        self.assertEqual(got.isoformat(),'2027-11-01T00:00:00+01:00')

    def test_before_release_today_is_due_today(self):
        self.assertEqual(next_nominal(dt.datetime(2026,12,6,23,59,tzinfo=ZONE)).isoformat(),'2026-12-07T00:00:00+01:00')

    def test_after_midnight_rolls_to_next_weekday(self):
        self.assertEqual(next_nominal(dt.datetime(2026,12,7,0,1,tzinfo=ZONE)).isoformat(),'2026-12-08T00:00:00+01:00')

if __name__=='__main__':unittest.main()
