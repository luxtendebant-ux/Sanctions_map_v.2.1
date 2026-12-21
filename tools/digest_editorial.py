"""Check release evidence and editorial requirements against the exact PPTM.

No legal conclusions are inferred by this checker. The audit must be substantive.
Usage: digest_editorial.py ready.pptm review.json output.editorial.json
"""
import argparse
import hashlib
import json
import re
from pathlib import Path
from zipfile import ZipFile
import cv2
import numpy as np
import digest_pptx as pkg
from digest_attachment import inspect

CONTACT = 'TradePolicyCompliance@irkutskoil.ru'


def check(ready, review):
    ready=Path(ready); review=json.loads(Path(review).read_text(encoding='utf-8'))
    data=ready.read_bytes(); content=inspect(data); notices=[]
    sources={x['id']:x for x in review['sources']}
    if not sources: raise ValueError('No source audit')
    for source in sources.values():
        for field in ('url','title','checked_at','coverage','status'):
            if not source.get(field): raise ValueError('Incomplete source audit: '+source['id'])
        if source['status']!='verified': notices.append('Ограничение сверки источника '+source['id']+': '+source['coverage'])
        else:
            evidence=Path(source.get('evidence_path',''))
            if not evidence.is_file() or hashlib.sha256(evidence.read_bytes()).hexdigest()!=source.get('evidence_sha256'):
                raise ValueError('Verified source lacks matching saved evidence: '+source['id'])
    for scope in ('company','energy_sector'):
        impacts=review['impacts'].get(scope,[])
        if not impacts: raise ValueError('Missing impact conclusion: '+scope)
        for item in impacts:
            for field in ('consequence','applicability','recommendation','source_ids','locator'):
                if not item.get(field): raise ValueError('Impact missing '+field)
            if item.get('kind') not in ('adopted_measure','no_established_direct_impact'): raise ValueError('Speculative impact')
            if item.get('probability') is not None: raise ValueError('Forecasts excluded from digest conclusion')
            for sid in item['source_ids']:
                if sid not in sources or sources[sid]['status']!='verified': raise ValueError('Impact relies on unverified source')
    operator=review.get('operator_checks',[])
    if not operator or any(x.get('status')!='human_confirmed' for x in operator):
        notices.append('Факт человеческой проверки оператором не подтверждён. Выполнена автоматизированная сверка в указанном объёме; ограничения приведены ниже.')
    for item in operator:
        if item.get('status')=='human_confirmed' and not all(item.get(k) for k in ('human_name','human_checked_at','confirmation_reference','scope')):
            raise ValueError('Human confirmation lacks evidence')
    model=review.get('model_version','').strip()
    if not model or model in ('GPT-6','GPT','Codex') or not review.get('model_provenance'):
        raise ValueError('Exact model version and provenance required; do not guess')
    stamp='Карта 2.1 · '+model+' · '+review['release_date']
    qr_records=[]; qr_by_slide={}
    all_text=[]
    with ZipFile(ready) as z:
        parts={n:z.read(n) for n in z.namelist()}
        for name,raw in parts.items():
            if name.endswith('.xml') and name.startswith('ppt/'):
                auxiliary='\n'.join(pkg.texts(pkg.load_xml(raw)))
                if re.search(r'не\s+проверен[аоы]?\s+оператором',auxiliary,re.I):
                    raise ValueError('Operator disclaimer remains in presentation or notes')
        for slide in content['slides']:
            root=pkg.load_xml(parts[slide['part']]); text='\n'.join(pkg.texts(root))
            all_text.append(text)
            if re.search(r'не\s+проверен[аоы]?\s+оператором',text,re.I): raise ValueError('Operator disclaimer belongs in cover email only')
            if '{MODEL_VERSION}' in text or 'НЕ ДЛЯ ОТПРАВКИ' in text or '[Источник:' in text: raise ValueError('Unfilled template')
            if text.count(stamp)!=1: raise ValueError('Model stamp must match on every slide')
            base=pkg.posixpath.dirname(slide['part'])
            relpath=base+'/_rels/'+pkg.posixpath.basename(slide['part'])+'.rels'
            active=[]
            embeds={b.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed') for b in root.findall('.//a:blip',pkg.NS)}
            if relpath in parts:
                for rel in pkg.load_xml(parts[relpath]):
                    if not rel.get('Type','').endswith('/image') or rel.get('Id') not in embeds: continue
                    media=pkg.posixpath.normpath(pkg.posixpath.join(base,rel.get('Target'))).lstrip('/')
                    if not media.endswith('.png'): continue
                    image=cv2.imdecode(np.frombuffer(parts[media],np.uint8),cv2.IMREAD_COLOR)
                    if image is None: continue
                    decoded,_,_=cv2.QRCodeDetector().detectAndDecode(image)
                    if decoded: active.append(decoded)
            qr_by_slide[slide['part']]=active; qr_records.extend(active)
        last_text='\n'.join(pkg.texts(pkg.load_xml(parts[content['last_slide']['part']])))
        if CONTACT not in last_text or 'Строго конфиденциально' not in last_text: raise ValueError('Sample closing page missing')
        for position in (content['slides'][0]['part'],content['last_slide']['part']):
            if review['public_qr_summary'] not in qr_by_slide[position]: raise ValueError('Current summary QR missing on cover or closing')
        urls={x['url'] for x in sources.values() if x['status']=='verified'}
        if not urls.intersection(qr_records): raise ValueError('No verified primary-source QR')
    normalized=lambda s: re.sub(r'\s+','',s).casefold()
    published=normalized('\n'.join(all_text))
    for impacts in review['impacts'].values():
        for item in impacts:
            for key in ('consequence','applicability','recommendation'):
                if normalized(item[key]) not in published: raise ValueError('Audited impact missing from slides: '+key)
    return {'schema':'cm21-digest-editorial/1','status':'pass','ready_sha256':content['sha256'],
            'model_stamp':stamp,'slide_count':content['slide_count'],'last_slide':content['last_slide'],
            'review_sha256':hashlib.sha256(json.dumps(review,sort_keys=True,ensure_ascii=False).encode()).hexdigest(),
            'mail_notices':notices,'qr_payloads':qr_records}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('ready');p.add_argument('review');p.add_argument('output');a=p.parse_args()
    result=check(a.ready,a.review);Path(a.output).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print('PASS editorial evidence; add mail_notices to accompanying email')
