import importlib.util
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from pptx import Presentation
from pptx.util import Inches, Pt

spec = importlib.util.spec_from_file_location('digest_pptx', Path(__file__).with_name('digest_pptx.py'))
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class DigestTests(unittest.TestCase):
    def fixture(self, path, text):
        p = Presentation()
        p.slide_width, p.slide_height = Inches(13.333), Inches(7.5)
        s = p.slides.add_slide(p.slide_layouts[6])
        box = s.shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(3))
        box.text_frame.text = text
        for para in box.text_frame.paragraphs:
            for run in para.runs: run.font.size = Pt(12.5)
        p.save(path)

    def test_text_objects_and_non_slide_parts_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d)/'a.pptx', Path(d)/'b.pptx'
            self.fixture(a, 'Кириллица: ООО «Тест», 12345\nВторая строка и ссылка https://example.com')
            report = builder.repair(a, b)
            self.assertTrue(report['text_preserved'])
            self.assertTrue(all(c['font_pt'] >= 14 for c in report['changes']))
            with ZipFile(a) as za, ZipFile(b) as zb:
                self.assertEqual(set(za.namelist()), set(zb.namelist()))
                for n in za.namelist():
                    if not n.startswith('ppt/slides/slide'):
                        self.assertEqual(za.read(n), zb.read(n))
            self.assertEqual(len(Presentation(b).slides[0].shapes), 1)

    def test_overflow_does_not_create_output(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d)/'a.pptx', Path(d)/'b.pptx'
            self.fixture(a, 'Полный юридический текст ' * 2000)
            with self.assertRaisesRegex(ValueError, 'does not fit'):
                builder.repair(a, b)
            self.assertFalse(b.exists())

    def test_missing_image_relationship_blocks_file(self):
        parts = {'ppt/slides/_rels/slide1.xml.rels': b'<Relationships><Relationship Target="../media/missing.png"/></Relationships>'}
        with self.assertRaisesRegex(ValueError, 'Missing relationship'):
            builder.package_check(parts)

    def test_original_cannot_be_overwritten(self):
        with self.assertRaisesRegex(ValueError, 'distinct output'):
            builder.repair('same.pptx', 'same.pptx')


if __name__ == '__main__': unittest.main()
