"""Normalize digest typography without dropping template objects or package parts.

Usage: python tools/digest_pptx.py input.pptx output.pptx
Requires lxml, Pillow and PyMuPDF. Fails closed when a text box cannot fit.
Always render and visually review the resulting file before delivery.
"""
import argparse
import hashlib
import json
import os
import posixpath
import re
import tempfile
import subprocess
import unicodedata
from copy import deepcopy
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from lxml import etree as E
from PIL import ImageFont

NS = {'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
      'p': 'http://schemas.openxmlformats.org/presentationml/2006/main'}
A = '{' + NS['a'] + '}'
EMU_PT = 12700


def load_xml(raw):
    return E.fromstring(raw, E.XMLParser(resolve_entities=False, no_network=True))


def texts(root):
    return [''.join(n.itertext()) for n in root.findall('.//a:t', NS)]


def font(size, bold=False):
    directory = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
    return ImageFont.truetype(str(directory / ('arialbd.ttf' if bold else 'arial.ttf')), round(size * 4))


def height(text, width, size, bold=False):
    """Measure wrapping at 4x resolution, with 8% width and line-height reserve."""
    f = font(size, bold)
    lines = 0
    for line in text.split('\n'):
        current = ''
        lines += 1
        for token in re.findall(r'\S+\s*', line):
            if f.getlength(token.rstrip()) / 4 > width * .92:
                # Break long names/URLs conservatively, without changing their text.
                tokens = list(token)
            else:
                tokens = [token]
            for part in tokens:
                if current and f.getlength(current + part) / 4 > width * .92:
                    lines += 1
                    current = part.lstrip()
                else:
                    current += part
    return lines * size * 1.24


def package_check(parts, strict_text=True):
    for name, raw in parts.items():
        if name.endswith(('.xml', '.rels')):
            root = load_xml(raw)
            if strict_text:
                for para in root.findall('.//a:p', NS):
                    children = list(para)
                    for i, child in enumerate(children):
                        if child.tag == A+'endParaRPr' and i != len(children)-1:
                            raise ValueError(f'{name}: endParaRPr must be last; PowerPoint repair can discard text')
                        if child.tag == A+'pPr' and i != 0:
                            raise ValueError(f'{name}: pPr must be first')
            if name.endswith('.rels'):
                base = posixpath.dirname(posixpath.dirname(name))
                for rel in root:
                    if rel.get('TargetMode') == 'External':
                        continue
                    target = rel.get('Target', '')
                    resolved = posixpath.normpath(posixpath.join(base, target)).lstrip('/')
                    if resolved not in parts:
                        raise ValueError(f'Missing relationship target: {name}: {resolved}')


def repair(source, output):
    source, output = Path(source), Path(output)
    if output.suffix.lower() not in ('.pptx', '.pptm'):
        raise ValueError('Output must be a PowerPoint package')
    if source.resolve() == output.resolve():
        raise ValueError('Use a distinct output; preserve the delivered original')
    with ZipFile(source) as z:
        if z.testzip():
            raise ValueError('Invalid ZIP CRC')
        parts = {n: z.read(n) for n in z.namelist()}
    package_check(parts, strict_text=False)
    changes, errors = [], []
    for name in parts:
        if not re.fullmatch(r'ppt/slides/slide\d+\.xml', name):
            continue
        root = load_xml(parts[name])
        # Older clone-and-replace builders appended runs AFTER endParaRPr.
        # LibreOffice renders this invalid order; PowerPoint may remove the runs.
        for para in root.findall('.//a:p', NS):
            ends = para.findall('a:endParaRPr', NS)
            if len(ends) > 1: raise ValueError(f'{name}: duplicate endParaRPr')
            if ends:
                para.remove(ends[0]); para.append(ends[0])
        cover = any('Санкционный дайджест' in t for t in texts(root))
        before = '\n'.join(texts(root)).replace('\r', '')
        for sp in root.findall('.//p:sp', NS):
            tx = sp.find('p:txBody', NS)
            if tx is None or not texts(tx):
                continue
            ident = sp.find('p:nvSpPr/p:cNvPr', NS).get('id')
            xf = sp.find('p:spPr/a:xfrm', NS)
            if xf is None:
                errors.append(f'{name}:{ident}: inherited geometry requires explicit layout')
                continue
            off, ext = xf.find('a:off', NS), xf.find('a:ext', NS)
            y = int(off.get('y')) / EMU_PT
            w, h = int(ext.get('cx')) / EMU_PT, int(ext.get('cy')) / EMU_PT
            body = tx.find('a:bodyPr', NS)
            # PowerPoint does not consistently treat literal LF inside a:t as a break.
            for run in list(tx.findall('.//a:r', NS)):
                t = run.find('a:t', NS)
                if t is None or not t.text or '\n' not in t.text:
                    continue
                parent = run.getparent()
                index = parent.index(run)
                for i, line in enumerate(t.text.replace('\r', '').split('\n')):
                    if i:
                        parent.insert(index, E.Element(A + 'br')); index += 1
                    clone = deepcopy(run)
                    clone.find('a:t', NS).text = line
                    parent.insert(index, clone); index += 1
                parent.remove(run)
            content = []
            for para in tx.findall('a:p', NS):
                content.append(''.join(('\n' if c.tag == A+'br' else ''.join(c.itertext()) if c.tag in (A+'r', A+'fld') else '') for c in para))
            text = '\n'.join(content)
            old = [int(x.get('sz', '1400')) / 100 for x in tx.findall('.//a:rPr', NS)]
            size = max(old or [14])
            # Restrict header title to its own region; prevent title/stamp collisions.
            if y < 50 and w > 400 and size >= 18:
                ext.set('cx', str(round(min(w, 500) * EMU_PT)))
                ext.set('cy', str(round(48 * EMU_PT))); w, h = min(w, 500), 48
            small = y > 440 or (y < 50 and size < 18) or (size <= 12 and h < 30)
            minimum = 11 if small else 14
            preferred = max(minimum, min(size, 24))
            if h > 100:
                preferred = max(preferred, 16)
            bold = any(x.get('b') == '1' for x in tx.findall('.//a:rPr', NS))
            available_w = w - sum(int(body.get(k, '91440')) / EMU_PT for k in ('lIns', 'rIns'))
            available_h = h - sum(int(body.get(k, '45720')) / EMU_PT for k in ('tIns', 'bIns'))
            chosen = None
            # Use empty vertical space before considering a smaller font. Text
            # cannot grow through the next text box in the same horizontal lane.
            needed = height(text, available_w, minimum, bold)
            if needed > available_h:
                x = int(off.get('x')) / EMU_PT
                slide_size = load_xml(parts['ppt/presentation.xml']).find('p:sldSz', NS)
                limit = int(slide_size.get('cy')) / EMU_PT - 10
                for other in root.findall('.//p:sp', NS):
                    if other is sp or not other.findall('.//a:t', NS): continue
                    ox = other.find('p:spPr/a:xfrm', NS)
                    if ox is None: continue
                    oo, oe = ox.find('a:off', NS), ox.find('a:ext', NS)
                    left, top = int(oo.get('x')) / EMU_PT, int(oo.get('y')) / EMU_PT
                    right = left + int(oe.get('cx')) / EMU_PT
                    if top > y + 1 and left < x + w and right > x:
                        limit = min(limit, top - 4)
                padding = h - available_h
                if needed + padding <= limit - y:
                    h = needed + padding + .5
                    ext.set('cy', str(round(h * EMU_PT)))
                    available_h = h - padding
            for half in range(round(preferred*2), round(minimum*2)-1, -1):
                candidate = half / 2
                if height(text, available_w, candidate, bold) <= available_h:
                    chosen = candidate; break
            if chosen is None:
                errors.append(f'{name}:{ident}: text does not fit at {minimum}pt; split content across slides')
                continue
            for k in ('lIns', 'rIns', 'tIns', 'bIns'):
                body.set(k, body.get(k, '91440' if k in ('lIns', 'rIns') else '45720'))
            for child in list(body):
                if child.tag in (A+'noAutofit', A+'normAutofit', A+'spAutoFit'):
                    body.remove(child)
            body.append(E.Element(A+'noAutofit'))
            for para in tx.findall('a:p', NS):
                pp = para.find('a:pPr', NS)
                if pp is not None:
                    for child in list(pp):
                        if child.tag in (A+'spcBef', A+'spcAft', A+'lnSpc'):
                            pp.remove(child)
            for rp in tx.findall('.//a:rPr', NS) + tx.findall('.//a:endParaRPr', NS):
                rp.set('sz', str(round(chosen * 100)))
                for tag in ('latin', 'ea', 'cs'):
                    node = rp.find('a:'+tag, NS)
                    if node is not None: rp.remove(node)
                # OOXML requires latin, ea, cs before sym/hyperlink/extLst.
                index = next((i for i, c in enumerate(rp) if c.tag in
                              (A+'sym', A+'hlinkClick', A+'hlinkMouseOver', A+'rtl', A+'extLst')), len(rp))
                for tag in ('latin', 'ea', 'cs'):
                    rp.insert(index, E.Element(A+tag, typeface='Arial')); index += 1
                # Darken pale footer text, keeping white titles on the dark header.
                if y > 490:
                    fill = rp.find('a:solidFill', NS)
                    if fill is not None:
                        for c in list(fill): fill.remove(c)
                        E.SubElement(fill, A+'srgbClr', val='D7E9E4' if cover else '455E56')
            changes.append({'slide': name, 'shape': ident, 'font_pt': chosen})
        # Compare content modulo line segmentation only, never silently truncate.
        after = '\n'.join(texts(root)).replace('\r', '')
        if re.sub(r'\s+', '', before) != re.sub(r'\s+', '', after):
            raise ValueError(f'Text preservation failed: {name}')
        parts[name] = E.tostring(root, encoding='UTF-8', xml_declaration=True, standalone=True)
    if errors:
        raise ValueError('\n'.join(errors))
    if output.suffix.lower() == '.pptm':
        types = load_xml(parts['[Content_Types].xml'])
        for node in types:
            if node.get('PartName') == '/ppt/presentation.xml':
                node.set('ContentType', 'application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml')
        parts['[Content_Types].xml'] = E.tostring(types, encoding='UTF-8', xml_declaration=True, standalone=True)
    elif any('vbaProject' in n for n in parts):
        raise ValueError('Do not convert a macro-bearing package to pptx')
    package_check(parts)
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix='.pptx', dir=output.parent)
    os.close(fd)
    try:
        with ZipFile(tmp, 'w', ZIP_DEFLATED) as z:
            for name, raw in parts.items(): z.writestr(name, raw)
        os.replace(tmp, output)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
    report = {'schema': 'cm21-digest-pptx-qa/1', 'status': 'structural-pass-visual-review-required',
              'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
              'pptx_sha256': hashlib.sha256(output.read_bytes()).hexdigest(), 'text_preserved': True,
              'objects_and_parts_preserved': True, 'changes': changes}
    output.with_suffix('.qa.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return report


def render_check(output, soffice):
    """Independent Office renderer; compare every paragraph to rendered text."""
    import pymupdf
    output = Path(output).resolve()
    rendered = output.parent / (output.stem + '-rendered')
    rendered.mkdir(exist_ok=True)
    pdf = rendered / (output.stem + '.pdf')
    pdf.unlink(missing_ok=True)
    for old in rendered.glob('slide-*.png'): old.unlink()
    with tempfile.TemporaryDirectory(prefix='cm21-office-') as profile:
        subprocess.run([soffice, '-env:UserInstallation='+Path(profile).as_uri(),
                        '--headless', '--convert-to', 'pdf', '--outdir', str(rendered), str(output)],
                       check=True, timeout=120, capture_output=True)
    def norm(s):
        return re.sub(r'\s+', '', unicodedata.normalize('NFKC', s)).replace('\u00ad', '')
    with ZipFile(output) as z, pymupdf.open(pdf) as doc:
        presentation = load_xml(z.read('ppt/presentation.xml'))
        ids = presentation.find('p:sldIdLst', NS)
        rels = load_xml(z.read('ppt/_rels/presentation.xml.rels'))
        targets = {r.get('Id'): posixpath.normpath(posixpath.join('ppt', r.get('Target'))).lstrip('/') for r in rels}
        if len(doc) != len(ids): raise ValueError('Rendered slide count differs')
        for i, sid in enumerate(ids):
            name = targets[sid.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')]
            root = load_xml(z.read(name))
            page = doc[i]
            visible = norm(page.get_text())
            for para in root.findall('.//p:txBody/a:p', NS):
                expected = norm(''.join(texts(para)))
                if expected and expected not in visible:
                    raise ValueError(f'Slide {i+1}: rendered text missing; delivery blocked')
            page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5)).save(rendered / f'slide-{i+1}.png')
    report_path = output.with_suffix('.qa.json')
    report = json.loads(report_path.read_text(encoding='utf-8'))
    report.update(rendered_text_preserved=True, rendered_slide_count=len(ids),
                  status='render-pass-visual-review-required')
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source'); parser.add_argument('output')
    parser.add_argument('--soffice', default='C:/Program Files/LibreOffice/program/soffice.exe')
    args = parser.parse_args()
    repair(args.source, args.output)
    render_check(args.output, args.soffice)
    print('PASS package, text preservation, readable font fit and rendered text; visual review required')
