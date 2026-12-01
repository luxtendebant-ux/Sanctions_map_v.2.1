"""Public health state. Email receipt details and private analysis stay local."""
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import datetime as dt
import hashlib
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo
from event_queue import write_atomic

TZ = ZoneInfo('Europe/Amsterdam')


def assess(data, now):
    now = now.astimezone(TZ)
    issues = []
    if data['map'].get('validation', 'passed') != 'passed':
        issues.append('Локальные проверки не привязаны к текущему HTML')
    cut = dt.datetime.strptime(data['map']['cut'], '%d.%m.%Y').date()
    if now.hour >= 8 and cut != now.date():
        issues.append('К 08:00 Europe/Amsterdam отсутствует сегодняшний срез карты')
    checked = data.get('lists', {}).get('checked_at')
    if not checked or now - dt.datetime.fromisoformat(checked.replace('Z', '+00:00')) > dt.timedelta(hours=3):
        issues.append('Проверка официальных списков старше трёх часов')
    failed = data.get('lists', {}).get('unavailable', [])
    if failed:
        issues.append('Недоступны официальные списки: '+', '.join(failed))
    for event in data.get('delivery', {}).get('items', []):
        observed = dt.datetime.fromisoformat(event['observed_at'].replace('Z', '+00:00'))
        if event['status'] in ('sent', 'excluded', 'baseline'):
            continue
        if now - observed > dt.timedelta(hours=2):
            issues.append('Санкционные кандидаты ожидают проверки или подтверждённой отправки более двух часов')
            break
    return issues


def build(root, now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    load = lambda name, fallback: json.loads((root/name).read_text(encoding='utf-8')) if (root/name).exists() else fallback
    meta = load('map-data-open.json', {})['meta']
    proof = load('validation-attestation.json', {})
    receipts = {x['event_id']: x for x in load('digest-receipts.json', {'items': []})['items']}
    delivery = []
    for item in load('digest-queue.json', {'items': []})['items']:
        receipt = receipts.get(item['event_id'], {})
        status = receipt.get('status', 'needs_primary_review')
        if status == 'sent' and not (receipt.get('message_sha256') and receipt.get('sent_at')):
            status = 'delivery_unconfirmed'
        delivery.append({'event_id': item['event_id'], 'observed_at': item['observed_at'], 'status': status})
    html_hash = hashlib.sha256((root/'index.html').read_bytes()).hexdigest()
    verified = proof.get('html_sha256') == html_hash and all(proof.get(k) for k in ('secure_map','private_smoke','visual'))
    data = {'schema': 'cm21-status/1', 'timezone': 'Europe/Amsterdam',
            'checked_at': now.isoformat(timespec='seconds'),
            'map': {'cut': meta['cut'], 'updated_at': meta['updatedAt'],
                    'html_sha256': html_hash,
                    'last_successful_run': proof.get('checked_at') if verified else None, 'validation': 'passed' if verified else 'unconfirmed'},
            'lists': load('screen-fetch-status.json', {}), 'delivery': {'items': delivery}}
    data['issues'] = assess(data, now)
    data['health'] = 'attention' if data['issues'] else 'ok'
    return data


if __name__ == '__main__':
    root = Path(sys.argv[1] if len(sys.argv)>1 else '.')
    data = build(root)
    write_atomic(root/'status.json', data)
    print(json.dumps({'health': data['health'], 'issues': data['issues']}, ensure_ascii=False))
