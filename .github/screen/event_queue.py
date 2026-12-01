"""Durable, public candidate queue; candidates are not confirmed designations."""
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import sys


def russian_link(item):
    # Broad selection includes Russian companies designated under non-Russia regimes.
    # Unknown links go to review, never disappear because the heuristic missed them.
    text = json.dumps({k: item.get(k) for k in ('n', 'a', 'p', 'c', 'x')}, ensure_ascii=False)
    return bool(re.search(r'russi|russie|russland|росси|\bRUS\b|RUSSIA|RU[-_]|INN\d|иркут|irkut|\bINK[- ]?CAPITAL', text, re.I))


def event_id(item):
    # Include first-observed date: a genuine relisting must not be deduplicated away.
    return hashlib.sha256(f"{item['s']}|{item['i']}|{item['d']}|{item['op']}".encode()).hexdigest()[:24]


def merge(delta, previous, index):
    cols = index['cols']
    current = {(row[0], row[1]): dict(zip(cols, row)) for row in index['e']}
    records = {item['event_id']: item for item in previous.get('items', [])}
    for raw in delta['items']:
        if raw.get('op') not in ('add', 'amend'):
            continue
        event = {**raw, **current.get((raw['s'], raw['i']), {})}
        eid = event_id(event)
        if eid in records:
            continue
        records[eid] = {'event_id': eid, 'observed_at': delta['built'],
                        'russian_link': russian_link(event), 'status': 'needs_primary_review',
                        'record': event}
    return {'schema': 'cm21-event-queue/1', 'items': list(records.values())}


def write_atomic(path, data):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1)+'\n', encoding='utf-8')
    temporary.replace(path)


if __name__ == '__main__':
    root = Path(sys.argv[1] if len(sys.argv)>1 else '.')
    queue = root/'digest-queue.json'
    previous = json.loads(queue.read_text(encoding='utf-8')) if queue.exists() else {}
    data = merge(json.loads((root/'screen-delta.json').read_text(encoding='utf-8')), previous,
                 json.loads((root/'screen-index.json').read_text(encoding='utf-8')))
    write_atomic(queue, data)
    print(json.dumps({'candidates': len(data['items']), 'russian_link': sum(x['russian_link'] for x in data['items'])}))
