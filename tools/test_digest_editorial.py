import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from pptx import Presentation
from pptx.util import Inches
import digest_pptx
import digest_template as form
import digest_editorial as editorial


class EditorialTests(unittest.TestCase):
    def fixture(self, d):
        evidence=d/'evidence.txt';evidence.write_text('Unit test primary-source fixture',encoding='utf-8')
        source={'id':'A','url':'https://example.test/act','title':'Fixture','checked_at':'2026-12-21T00:00:00Z',
                'coverage':'Fixture paragraph 1','status':'verified','evidence_path':str(evidence),
                'evidence_sha256':hashlib.sha256(evidence.read_bytes()).hexdigest()}
        item={'kind':'adopted_measure','consequence':'Последствие из нормы.', 'applicability':'Условие применимости.',
              'recommendation':'Проверить операцию.', 'source_ids':['A'],'locator':'Fixture paragraph 1'}
        review={'sources':[source],'impacts':{'company':[item.copy()],'energy_sector':[item.copy()]},
                'operator_checks':[], 'model_version':'fixture-model-1','model_provenance':'unit test',
                'release_date':'21.12.2026','public_qr_summary':'Публичное резюме теста.'}
        p=Presentation();p.slide_width=Inches(13.333);p.slide_height=Inches(7.5)
        for i in range(2):
            s=p.slides.add_slide(p.slide_layouts[6])
            form.text(s,'Карта 2.1 · fixture-model-1 · 21.12.2026',.4,.15,8.5,.4,11)
            form.qr(s,review['public_qr_summary'],10,.8,'Резюме','content')
            form.text(s,'Последствие из нормы.\nУсловие применимости.\nПроверить операцию.',.5,1.3,7,3,18)
            if not i: form.qr(s,source['url'],8,4,'Акт','source')
            else: form.text(s,editorial.CONTACT+'\nСтрого конфиденциально',.5,5,10,1,16)
        candidate=d/'candidate.pptx';p.save(candidate);ready=d/'ready.pptm';digest_pptx.repair(candidate,ready)
        audit=d/'review.json';audit.write_text(json.dumps(review,ensure_ascii=False),encoding='utf-8')
        return ready,audit,review

    def test_exact_model_sources_impacts_closing_qr_and_mail_notice(self):
        with tempfile.TemporaryDirectory() as tmp:
            ready,audit,review=self.fixture(Path(tmp))
            report=editorial.check(ready,audit)
            self.assertEqual(report['status'],'pass');self.assertEqual(report['slide_count'],2)
            self.assertIn('человеческой проверки',report['mail_notices'][0])
            review['operator_checks']=[{'status':'human_confirmed','human_name':'Fake'}]
            audit.write_text(json.dumps(review),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'Human confirmation'): editorial.check(ready,audit)

    def test_speculation_and_unverified_impact_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            ready,audit,review=self.fixture(Path(tmp))
            review['impacts']['company'][0]['probability']=.5
            audit.write_text(json.dumps(review),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'Forecasts'): editorial.check(ready,audit)
            review['impacts']['company'][0].pop('probability');review['sources'][0]['status']='partial'
            audit.write_text(json.dumps(review),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'unverified'): editorial.check(ready,audit)


if __name__=='__main__':unittest.main()
