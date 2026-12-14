"""Regress the Canadian issuer's XML-named OOXML export using inert records."""
import io
import unittest
import zipfile
import xml.etree.ElementTree as ET
import build_screen_index as screen

NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'


def workbook(formula=False, missing=False, duplicate=False, date1904=False, ambiguous=False):
    out = io.BytesIO()
    headers = list(screen.CA_HEADERS)
    fields = ['Russia / Russie', '', 'Example', 'Test', 'Alias A; Alias B', '', '1972', '1', '7', '44102']
    if missing: fields[8] = ''
    root = ET.Element('worksheet', xmlns=NS); data = ET.SubElement(root, 'sheetData')
    for r, values in enumerate([headers, fields, *([fields] if duplicate else [])], 1):
        row = ET.SubElement(data, 'row', r=str(r))
        for col, value in enumerate(values):
            cell = ET.SubElement(row, 'c', r=chr(65+col)+str(r))
            if r > 1 and col == 9:
                cell.set('s', '1'); ET.SubElement(cell, 'v').text = value
            else:
                cell.set('t', 'inlineStr'); ET.SubElement(ET.SubElement(cell, 'is'), 't').text = value
            if formula and r > 1 and col == 0: ET.SubElement(cell, 'f').text = 'UNTRUSTED()'
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('xl/workbook.xml', '<workbook xmlns="'+NS+'"><workbookPr date1904="'+str(int(date1904))+'"/></workbook>')
        z.writestr('xl/styles.xml', '<styleSheet xmlns="'+NS+'"><cellXfs><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs></styleSheet>')
        z.writestr('xl/worksheets/sheet7.xml', ET.tostring(root))
        if ambiguous: z.writestr('xl/worksheets/sheet2.xml', ET.tostring(root))
        z.writestr('xl/worksheets/sheet3.xml', '<worksheet xmlns="'+NS+'"><sheetData><row><c t="inlineStr"><is><t>Pivot totals</t></is></c></row></sheetData></worksheet>')
    return out.getvalue()


class CanadaFormatTests(unittest.TestCase):
    def test_original_xml_is_still_supported(self):
        raw=b'<root><record><Country-Pays>Russia / Russie</Country-Pays><Schedule-Annexe>1</Schedule-Annexe><Item-NumeroDarticle>7</Item-NumeroDarticle><GivenName-Prenom>Test</GivenName-Prenom><LastName-NomDeFamille>Example</LastName-NomDeFamille></record></root>'
        rows,_=screen.parse_ca({'xml':raw})
        self.assertEqual((rows[0]['i'],rows[0]['n']),('Russia/1/7','Test Example'))

    def test_workbook_data_is_selected_by_headers_not_sheet_number(self):
        rows,_=screen.parse_ca({'xml':workbook()})
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]['i'],'Russia/1/7')
        self.assertEqual(rows[0]['a'],['Alias A','Alias B']);self.assertEqual(rows[0]['l'],'2020-09-28')
        self.assertEqual(rows[0]['b'],'1972')

    def test_1904_calendar_is_respected(self):
        rows,_=screen.parse_ca({'xml':workbook(date1904=True)})
        self.assertEqual(rows[0]['l'],'2024-09-29')

    def test_formula_missing_identity_duplicate_or_ambiguous_table_fails_closed(self):
        for setting in ['formula','missing','duplicate','ambiguous']:
            with self.subTest(setting=setting),self.assertRaises(ValueError):
                screen.parse_ca({'xml':workbook(**{setting:True})})

    def test_unrelated_zip_is_not_a_sanctions_list(self):
        out=io.BytesIO()
        with zipfile.ZipFile(out,'w') as z:z.writestr('unrelated.xml','<not-a-list/>')
        with self.assertRaises((KeyError,ValueError)):screen.parse_ca({'xml':out.getvalue()})


if __name__=='__main__':unittest.main()
