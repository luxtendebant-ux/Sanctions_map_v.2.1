import json
from pathlib import Path
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from digest_gate import atomic,semantic

class GateTests(unittest.TestCase):
    def test_fatca_change_is_seen_but_fetch_date_is_not(self):
        data={'fatcaCards':[{'id':'fatca','items':[{'title':'Reporting','desc':'Old rule','verified':'2026-12-06'}]}]}
        before=semantic(data)
        data['fatcaCards'][0]['items'][0]['verified']='2026-12-07'
        self.assertEqual(before,semantic(data))
        data['fatcaCards'][0]['items'][0]['desc']='New rule'
        self.assertNotEqual(before,semantic(data))

    def test_parallel_cache_writes_produce_one_complete_document(self):
        with tempfile.TemporaryDirectory(prefix='cm21-atomic-test-') as tmp:
            target=Path(tmp)/'state.json'
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(lambda i:atomic(target,{'sequence':i,'payload':str(i)*1000}),range(32)))
            data=json.loads(target.read_text(encoding='utf-8'))
            self.assertEqual(data['payload'],str(data['sequence'])*1000)
            self.assertEqual(list(Path(tmp).glob('*.tmp')),[])

if __name__=='__main__':unittest.main()
