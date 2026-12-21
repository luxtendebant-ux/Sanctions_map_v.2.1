"""Freeze a validated digest for attachment; verify exact sent/downloaded bytes.

No sending, no rebuilding. prepare READY --qa QA --visual-review REVIEW --out DIR
verify MANIFEST ATTACHMENT checks the byte-exact attachment after MIME decoding.
"""
import argparse
import hashlib
import json
import os
import tempfile
import html
import re
from pathlib import Path
from zipfile import ZipFile
from email.message import EmailMessage
from email import policy
from email.parser import BytesParser
import digest_pptx as pptx

MIME = 'application/vnd.ms-powerpoint.presentation.macroEnabled.12'


def inspect(data):
    import io
    with ZipFile(io.BytesIO(data)) as z:
        if z.testzip(): raise ValueError('ZIP CRC failure')
        names = z.namelist()
        if len(set(names)) != len(names): raise ValueError('Duplicate ZIP parts')
        parts = {n: z.read(n) for n in names}
    pptx.package_check(parts)
    root = pptx.load_xml(parts['ppt/presentation.xml'])
    rels = pptx.load_xml(parts['ppt/_rels/presentation.xml.rels'])
    targets = {r.get('Id'): pptx.posixpath.normpath(pptx.posixpath.join('ppt', r.get('Target'))).lstrip('/') for r in rels}
    slides = []
    for sid in root.find('p:sldIdLst', pptx.NS):
        target = targets[sid.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')]
        text = '\n'.join(pptx.texts(pptx.load_xml(parts[target])))
        if not text.strip(): raise ValueError('Empty text slide; delivery blocked')
        slides.append({'part': target, 'text_sha256': hashlib.sha256(text.encode()).hexdigest()})
    if not slides: raise ValueError('No slides')
    return {'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data), 'slides': slides,
            'slide_count': len(slides), 'last_slide': slides[-1]}


def verify(manifest, attachment):
    expected = json.loads(Path(manifest).read_text(encoding='utf-8'))
    actual = inspect(Path(attachment).read_bytes())
    if actual != expected['content']: raise ValueError('Attachment differs from approved ready file')
    return actual


def prepare(ready, qa, visual_review, out):
    qa_path = str(Path(qa).resolve())
    ready = Path(ready).resolve()
    if ready.suffix.lower() != '.pptm':
        raise ValueError('Future digest attachments must use .pptm')
    data = ready.read_bytes()
    content = inspect(data)
    with ZipFile(ready) as z:
        types = pptx.load_xml(z.read('[Content_Types].xml'))
        main_type = next((n.get('ContentType') for n in types if n.get('PartName') == '/ppt/presentation.xml'), None)
        if main_type != 'application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml':
            raise ValueError('Renaming pptx to pptm is not a valid format conversion')
    qa = json.loads(Path(qa).read_text(encoding='utf-8'))
    if qa.get('pptx_sha256') != content['sha256'] or qa.get('rendered_slide_count') != content['slide_count'] or not qa.get('rendered_text_preserved') or qa.get('status') != 'render-pass-visual-review-required':
        raise ValueError('QA missing, stale or not successful')
    visual = json.loads(Path(visual_review).read_text(encoding='utf-8'))
    reviewed = visual.get('items', [visual])
    if not any(r.get('sha256') == content['sha256'] and r.get('slides_viewed') == content['slide_count'] and str(r.get('result', '')).startswith('PASS') for r in reviewed):
        raise ValueError('Visual review does not cover this exact file and all slides')
    # Offline MIME round trip: check binary payload, media type and filename.
    msg = EmailMessage(policy=policy.SMTP)
    msg.set_content('Local attachment integrity check; never sent')
    msg.add_attachment(data, maintype='application', subtype=MIME.split('/')[1], filename=ready.name)
    restored = list(BytesParser(policy=policy.default).parsebytes(msg.as_bytes()).iter_attachments())
    if len(restored) != 1 or restored[0].get_payload(decode=True) != data or restored[0].get_content_type().lower() != MIME.lower() or restored[0].get_filename() != ready.name:
        raise ValueError('MIME round trip failed')
    dest = Path(out).resolve() / content['sha256']
    dest.mkdir(parents=True, exist_ok=True)
    attachment = dest / ready.name
    if attachment.exists() and attachment.read_bytes() != data:
        raise ValueError('Staged attachment differs; refuse overwrite')
    if not attachment.exists():
        fd, tmp = tempfile.mkstemp(dir=dest)
        try:
            with os.fdopen(fd, 'wb') as f: f.write(data)
            os.replace(tmp, attachment)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
    manifest = dest / 'attachment-manifest.json'
    record = {'schema': 'cm21-digest-attachment/1', 'content': content,
              'source_path': str(ready), 'attachment_path': str(attachment), 'mime_type': MIME,
              'qa_path': qa_path, 'visual_review_path': str(Path(visual_review).resolve()),
              'mime_roundtrip': True, 'delivery_status': 'prepared-not-sent'}
    manifest.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    verify(manifest, attachment)
    return {'manifest': str(manifest), 'attachment_files': [str(attachment)], **content}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    a = sub.add_parser('prepare'); a.add_argument('ready'); a.add_argument('--qa', required=True)
    a.add_argument('--visual-review', required=True); a.add_argument('--out', required=True)
    a.add_argument('--editorial', required=True); a.add_argument('--mail-body', required=True)
    b = sub.add_parser('verify'); b.add_argument('manifest'); b.add_argument('attachment')
    args = p.parse_args()
    if args.command == 'prepare':
        editorial=json.loads(Path(args.editorial).read_text(encoding='utf-8'))
        sha=hashlib.sha256(Path(args.ready).read_bytes()).hexdigest()
        if editorial.get('status')!='pass' or editorial.get('ready_sha256')!=sha:
            raise ValueError('Editorial report missing or stale')
        body=Path(args.mail_body).read_text(encoding='utf-8')
        normalized=lambda s: re.sub(r'\s+',' ',html.unescape(re.sub('<[^>]*>',' ',s))).strip()
        for notice in editorial['mail_notices']:
            if normalized(notice) not in normalized(body): raise ValueError('Cover email omits a verification limitation')
        result = prepare(args.ready, args.qa, args.visual_review, args.out)
        manifest=Path(result['manifest']); record=json.loads(manifest.read_text(encoding='utf-8'))
        record.update(editorial_sha256=hashlib.sha256(Path(args.editorial).read_bytes()).hexdigest(),
                      mail_body_sha256=hashlib.sha256(body.encode()).hexdigest(),mail_notices=editorial['mail_notices'])
        manifest.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    else: result = verify(args.manifest, args.attachment)
    print(json.dumps(result, ensure_ascii=False))
