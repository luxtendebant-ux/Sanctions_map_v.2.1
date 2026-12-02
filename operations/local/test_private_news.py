import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import private_news

class NewsTests(unittest.TestCase):
    def test_receipt_requires_gmail_id(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'private-news-state.json').write_text(json.dumps({'hits':[{'hit_id':'a'},{'hit_id':'b'},{'hit_id':'c'}]}))
            (root/'private-news-receipts.json').write_text(json.dumps({'items':[{'hit_id':'a','status':'sent'},
                {'hit_id':'b','status':'sent','gmail_message_id':'confirmed'},{'hit_id':'c','status':'historical'}]}))
            self.assertEqual(private_news.pending(root),['a'])

    def test_failed_feed_not_negative_result(self):
        with patch.object(private_news.urllib.request,'urlopen',side_effect=TimeoutError):
            _,result=private_news.fetch(('test','https://example.test/feed'))
        self.assertFalse(result['ok'])
        self.assertEqual(result['articles'],[])

    def test_only_general_feed_requests(self):
        self.assertTrue(all('ИНК' not in u and 'Buinov' not in u and 'Sedykh' not in u for u in private_news.FEEDS.values()))

    def test_helper_failure_preserves_pending(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'private-news-state.json').write_text(json.dumps({'hits':[{'hit_id':'old'}]}))
            saved=[]
            with patch.object(private_news,'FEEDS',{}):
                result=private_news.check(root,'test',lambda path,state:saved.append(state))
            self.assertFalse(result['news_screening_ok'])
            self.assertEqual(saved[0]['coverage'],'partial')
            self.assertEqual(saved[0]['hits'],[{'hit_id':'old'}])

    def test_hour_cache_does_not_fetch_again(self):
        import datetime as dt
        import importlib.util
        import sys
        sys.path.append(str(Path(__file__).resolve().parents[3]/'.codex'))
        spec=importlib.util.spec_from_file_location('candidate_hourly',Path(__file__).with_name('private_hourly.py'))
        hourly=importlib.util.module_from_spec(spec);spec.loader.exec_module(hourly)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'private-hourly-state.json').write_text(json.dumps({'checked_at':dt.datetime.now(dt.timezone.utc).isoformat()}))
            with patch.object(hourly,'ROOT',root),patch.object(hourly,'signal',side_effect=AssertionError('network repeated')),patch.object(hourly,'check_news',side_effect=AssertionError('news repeated')):
                self.assertFalse(hourly.check_hourly()['private_changed'])

        import io
        with patch.object(hourly.urllib.request,'urlopen',return_value=io.BytesIO(b'<html><script>challenge()</script></html>')):
            source,result=hourly.signal(('TEST','https://example.test/'))
        self.assertEqual(source,'TEST')
        self.assertFalse(result['ok'])
        self.assertNotIn('sha256',result)

if __name__=='__main__':unittest.main()
