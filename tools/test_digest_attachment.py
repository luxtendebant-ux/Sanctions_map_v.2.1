import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from pptx import Presentation
from pptx.util import Inches
import digest_pptx
import digest_attachment as guard


class AttachmentTests(unittest.TestCase):
    def fixture(self, path):
        p = Presentation()
        for text in ['Основной текст', 'Последняя страница: заключение']:
            s = p.slides.add_slide(p.slide_layouts[6])
            s.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(3)).text = text
        p.save(path)

    def test_exact_ready_file_and_mime_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); candidate = d/'candidate.pptx'; self.fixture(candidate)
            ready = d/'ready.pptm'; digest_pptx.repair(candidate, ready)
            c = guard.inspect(ready.read_bytes())
            qa = d/'qa.json'; qa.write_text(json.dumps({'pptx_sha256':c['sha256'], 'rendered_slide_count':2, 'rendered_text_preserved':True, 'status':'render-pass-visual-review-required'}))
            visual = d/'visual.json'; visual.write_text(json.dumps({'sha256':c['sha256'], 'slides_viewed':2, 'result':'PASS'}))
            r = guard.prepare(ready, qa, visual, d/'stage')
            self.assertEqual(guard.verify(r['manifest'], r['attachment_files'][0]), c)
            p = Presentation(candidate); p.slides._sldIdLst.remove(p.slides._sldIdLst[-1]); p.save(d/'missing-last.pptx')
            with self.assertRaisesRegex(ValueError, 'differs'): guard.verify(r['manifest'], d/'missing-last.pptx')
            qa.write_text('{}')
            with self.assertRaisesRegex(ValueError, 'QA'): guard.prepare(ready, qa, visual, d/'other')
            fake = d/'renamed.pptm'; fake.write_bytes(candidate.read_bytes())
            with self.assertRaisesRegex(ValueError, 'Renaming'): guard.prepare(fake, qa, visual, d/'fake')

    def test_powerpoint_invalid_paragraph_order_is_blocked_then_normalized(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d)/'a.pptx', Path(d)/'b.pptx'; self.fixture(a)
            with ZipFile(a) as z: parts = {n:z.read(n) for n in z.namelist()}
            root = digest_pptx.load_xml(parts['ppt/slides/slide1.xml'])
            para = root.find('.//'+digest_pptx.A+'p')
            para.insert(0, digest_pptx.E.Element(digest_pptx.A+'endParaRPr'))
            parts['ppt/slides/slide1.xml'] = digest_pptx.E.tostring(root)
            with ZipFile(a,'w',ZIP_DEFLATED) as z:
                for n,raw in parts.items(): z.writestr(n,raw)
            with self.assertRaisesRegex(ValueError, 'endParaRPr'): guard.inspect(a.read_bytes())
            digest_pptx.repair(a,b)
            self.assertEqual(guard.inspect(b.read_bytes())['slide_count'],2)


if __name__ == '__main__': unittest.main()
