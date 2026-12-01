"""Verify generated files describe precisely the HTML being published."""
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import json
import hashlib
from pathlib import Path
from export_open_map import read_public_fields

data = json.loads(Path('map-data-open.json').read_text(encoding='utf-8'))
data.pop('generated', None)
assert data == read_public_fields(Path('index.html').read_text(encoding='utf-8-sig')), 'Export differs from HTML'
ics = Path('deadlines.ics').read_text(encoding='utf-8')
assert ics.startswith('BEGIN:VCALENDAR\n') and ics.endswith('END:VCALENDAR\n')
assert 'X-WR-TIMEZONE:Europe/Amsterdam' in ics
assert ics.count('BEGIN:VEVENT\n') == len(data['deadlines']['items'])
status = json.loads(Path('status.json').read_text(encoding='utf-8'))
assert status['map']['cut'] == data['meta']['cut']
assert status['map']['html_sha256'] == hashlib.sha256(Path('index.html').read_bytes()).hexdigest()
assert status['map']['validation'] == 'passed', 'No successful local validation for current HTML'
print('PASS generated export, calendar, timezone and status agree with HTML')
