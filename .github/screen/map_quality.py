"""Deterministic publication contract. Does not fetch sources or infer legal facts."""
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import re

from export_open_map import PUBLIC_FIELDS, read_public_fields

ROOT = Path(__file__).resolve().parents[2]
GROUPS = ('sections', 'exportControl', 'russianMeasures', 'enforcement', 'fatcaCards')
TAGS = [
    'Финансовые санкции', 'Персональные санкции', 'Банки и расчёты', 'Замороженные активы',
    'Лицензии', 'Экспортный контроль', 'Двойное назначение', 'Импорт', 'Российские меры',
    'Вывоз из РФ', 'Пошлины', 'Квоты', 'Нефть', 'Газ и СПГ', 'Топливо', 'ТЭК',
    'Суда и перевозки', 'Страхование', 'Авиация', 'Промышленность', 'Металлы',
    'Сельское хозяйство', 'ИТ и связь', 'Криптоактивы', 'Услуги', 'Владение и контроль',
    'Инвестиции', 'Налоги и отчётность', 'Правоприменение', 'Судебная практика',
    'Противодействие отмыванию', 'Въезд и физлица', 'Права человека', 'Международная координация',
    'Законопроекты', 'Разъяснения', 'Обход санкций', 'Скрининг', 'Политика', 'Иные меры'
]
RULES = [
    ('Скрининг', r'скрининг|идентификац|стоп-лист|листинг|назначени|SDN|269/2014|UK Sanctions List|SEMA|персональн'),
    ('Лицензии', r'лиценз|\bGL\b|wind-down|waiver|сворачива'),
    ('Банки и расчёты', r'банк|расчёт|платёж|наличн|валют|счет|счёт|Ситибанк|ВТБ'),
    ('Замороженные активы', r'актив|замороз|конфискац|Euroclear|НРД'),
    ('Владение и контроль', r'владени|контрол[ья]|правило 50|корпоративн|траст'),
    ('Криптоактивы', r'крипт|A7A5|Garantex'),
    ('Пошлины', r'пошлин|тариф'), ('Квоты', r'квот'),
    ('Вывоз из РФ', r'запрет вывоза|Экспортные ограничения|вывоз|ФСТЭК'),
    ('Экспортный контроль', r'экспортный контроль|EAR|ECRA|BIS|FDP|Entity List|TDO|Annex IV|INKSNA'),
    ('Двойное назначение', r'двойно|dual-use|2021/821|Annex I'),
    ('Нефть', r'нефт|Нефть|Lukoil|price cap'), ('Газ и СПГ', r'газ|СПГ|СУГ|LNG|гелий'),
    ('Топливо', r'топлив|керосин|дизтоп'), ('ТЭК', r'ТЭК|Сахалин|атомн|уголь'),
    ('Суда и перевозки', r'суд[ао]|судоход|теневой флот|морские|РМРС|лизинг|транзит'),
    ('Страхование', r'страхован'), ('Авиация', r'авиа|Аэрофлот'),
    ('Металлы', r'металл|лом|золот|литий|титан|ВСМПО'),
    ('Сельское хозяйство', r'сельхоз|АПК|удобр|зерно|соя|бобов|кукуруз|гречих|продэмбарго'),
    ('ИТ и связь', r'ИТ|ЦОД|облач|кибер|связь|полупровод|Huawei'),
    ('Промышленность', r'промышл|оборудован|автомоб|ВПК|БПЛА|боеприпас|фанера'),
    ('Налоги и отчётность', r'налог|отчёт|ФНС|CRS|HMRC|BOI|363-ФЗ'),
    ('Противодействие отмыванию', r'AML|BSA|FinCEN|FINTRAC|PCMLTFA|Росфинмониторинг|отмыван|SAR'),
    ('Судебная практика', r'судебн|Суд ЕС|litigation|вердикт|иск'),
    ('Правоприменение', r'правопримен|обвинен|приговор|DOJ|OTSI|EРРО|EPPO|уголовн|признание вины|settlement|самораскрыт'),
    ('Обход санкций', r'обход|реэкспорт|контрабанд|ложное назнач'),
    ('Въезд и физлица', r'въезд|виз[аы]|физлиц|физическое лицо|граждане'),
    ('Права человека', r'права человека|дети|депортац|терроризм'),
    ('Международная координация', r'G7|REPO|координац|присоедин|нейтрал'),
    ('Законопроекты', r'законопроект|Конгресс|Палата|Сенат|H.R.|PAIPA|SOARS|предложени'),
    ('Разъяснения', r'разъяснен|FAQ|Руководство|база'),
    ('Российские меры', r'ответн|контрмер|Указ|ПП |недружеств|спецмер|специальные эконом'),
    ('Импорт', r'импорт|ввоз'), ('Инвестиции', r'инвестици|сделки с долями|недвижим'),
    ('Услуги', r'услуг|техническая помощь'),
    ('Политика', r'пакет|переговор|выбор|референдум|заявлен|слух|политик|культур|спорт|СМИ'),
    ('Финансовые санкции', r'финансов|EO |E.O.|Directive'),
    ('Персональные санкции', r'персональн'),
]


def canonical_tags(values):
    result = []
    for value in values:
        tag = value if value in TAGS else next((tag for tag, pattern in RULES if re.search(pattern, value, re.I)), 'Иные меры')
        if tag not in result:
            result.append(tag)
    return result


def deadline_state(item, day):
    """Elapsed is not evidence that a duty was performed or a licence extended."""
    date = dt.date.fromisoformat(item['date'][:10])
    if item.get('resolved'):
        return 'resolved'
    if date < day:
        return 'overdue'
    return 'today' if date == day else 'upcoming'


def replace_field(html, name, value):
    match = re.search(rf'^(?:let|const|var)\s+{name}\s*=\s*', html, re.M)
    _, end = json.JSONDecoder().raw_decode(html, match.end())
    return html[:match.end()] + json.dumps(value, ensure_ascii=False, indent=2) + html[end:]


def interface_hash(html):
    # Data and encrypted payloads are changeable; interface code and CSS are not.
    for name in [*PUBLIC_FIELDS.values(), 'RESTRICTED_ENCRYPTED', 'EVENTS_ENCRYPTED', 'CARD_ARCHIVE']:
        match = re.search(rf'^(?:let|const|var)\s+{name}\s*=\s*', html, re.M)
        if match:
            try:
                _, end = json.JSONDecoder().raw_decode(html, match.end())
                html = html[:match.end()] + 'null' + html[end:]
            except json.JSONDecodeError:
                pass
    # These are generated, readable static fallbacks from the same data slice.
    for ident in ['officerConclusionText', 'officerConclusionFootnote', 'shareCutoff', 'shareUpdatedAt',
                  'headerCutoff', 'footerCutoff', 'heroCutoff', 'footerUpdatedAt', 'headerUpdatedAt', 'lastUpdatedAt']:
        html = re.sub(rf'(<([\w]+)\b[^>]*\bid="{ident}"[^>]*>).*?(</\2>)', r'\1DATA\3', html, flags=re.S)
    return hashlib.sha256(html.encode()).hexdigest()


def normalize(path):
    html = path.read_text(encoding='utf-8-sig')
    data = read_public_fields(html)
    cut = data['meta']['cut']
    for group in GROUPS:
        for sec in data[group]:
            for item in sec['items']:
                original = item.get('originalTags', item.get('tags', []))
                item['originalTags'] = original
                item['tags'] = canonical_tags(original)
        html = replace_field(html, PUBLIC_FIELDS[group], data[group])
    for group in data['sourceRegistry']['groups']:
        for source in group['items']:
            if source.get('checked') != cut:
                source['carriedFrom'] = source.get('checked') or 'не установлено'
            else:
                source.pop('carriedFrom', None)
    html = replace_field(html, 'SOURCE_REGISTRY', data['sourceRegistry'])
    data['officerConclusion'].setdefault('review', {'name': None, 'date': None, 'status': 'not_reviewed'})
    html = replace_field(html, 'OFFICER_CONCLUSION', data['officerConclusion'])
    for ident, value in {'officerConclusionText': data['officerConclusion']['text'],
                         'officerConclusionFootnote': data['officerConclusion']['footnote'],
                         'shareCutoff': cut, 'shareUpdatedAt': data['meta']['updatedAt'],
                         'headerCutoff': cut, 'footerCutoff': cut,
                         'headerUpdatedAt': data['meta']['updatedAt'], 'footerUpdatedAt': data['meta']['updatedAt']}.items():
        import html as html_module
        html = re.sub(rf'(<([\w]+)\b[^>]*\bid="{ident}"[^>]*>).*?(</\2>)',
                      lambda m: m[1]+html_module.escape(value)+m[3], html, flags=re.S)
    path.write_text(html, encoding='utf-8', newline='\n')


def validate(path, attestation=True):
    html = path.read_text(encoding='utf-8-sig')
    data = read_public_fields(html)
    cut = data['meta']['cut']
    assert 'Sanctions_map_v.2.0' not in html, 'Retired map link'
    for group in GROUPS:
        for sec in data[group]:
            for item in sec['items']:
                assert set(item.get('tags', [])) <= set(TAGS), 'Unknown filter tag'
                assert re.fullmatch(r'[ABCD](?:/[ABCD])*', item.get('source', {}).get('level', '')), 'Missing source level'
                assert re.match(r'^https?://[^/\s]+(?:/|$)', item.get('source', {}).get('url', '')), 'Missing source URL'
    for group in data['sourceRegistry']['groups']:
        for source in group['items']:
            assert re.fullmatch(r'[ABCD](?:/[ABCD])*', source.get('level') or ''), 'Registry source level'
            assert source.get('checked') == cut or source.get('carriedFrom') == (source.get('checked') or 'не установлено'), 'Unmarked old registry row'
    conclusion = data['officerConclusion']
    assert re.search(r'оператор', conclusion['text'], re.I), 'Operator reservation missing'
    assert re.search(r'пробел|не подтверж|не заверш|н/с', conclusion['text'], re.I), 'Verification limits missing'
    assert conclusion['review'].get('status') in ('not_reviewed', 'reviewed'), 'Review status missing'
    if conclusion['review']['status'] == 'reviewed':
        assert conclusion['review'].get('name') and conclusion['review'].get('date'), 'False human review'
    for ident, expected in [('officerConclusionText', conclusion['text']), ('shareCutoff', cut), ('shareUpdatedAt', data['meta']['updatedAt'])]:
        import html as html_module
        match = re.search(rf'<([\w]+)\b[^>]*\bid="{ident}"[^>]*>(.*?)</\1>', html, re.S)
        assert match and html_module.unescape(match[2]) == expected, f'Stale static fallback: {ident}'
    # Confidential material is forbidden in public datasets. Public regulator names
    # remain permissible; no generic ban on an actually designated company's name.
    serialized = json.dumps(data, ensure_ascii=False)
    for pattern in [r'cm-(?:events-|digest-)?key\.txt', r'"(?:adminHash|passwordHash|watchlist|riskScale|beneficiaries)"\s*:', r'BEGIN (?:RSA |OPENSSH )?PRIVATE KEY']:
        assert not re.search(pattern, serialized, re.I), 'Private field exposed'
    baseline = (ROOT / '.github/policy/interface-approved.sha256')
    if baseline.exists():
        assert interface_hash(html) == baseline.read_text().strip(), 'Interface change requires operator-approved PR and refreshed baseline'
    if attestation:
        proof = json.loads((ROOT / 'validation-attestation.json').read_text())
        assert proof['html_sha256'] == hashlib.sha256(path.read_bytes()).hexdigest(), 'Local validation belongs to another HTML'
        assert proof['cut'] == cut and proof['secure_map'] and proof['private_smoke'] and proof['visual'], 'Incomplete local private validation'
        assert proof.get('risk_hmac') == (ROOT/'.github/policy/restricted-risk.hmac').read_text().strip(), 'Unapproved risk baseline'
    print('PASS publication contract: source levels, carry labels, 40 tags, static slice, privacy and interface'+('; local private validation bound to HTML' if attestation else ' (local proof checked separately)'))
    return data


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['normalize', 'validate', 'interface'])
    parser.add_argument('html', type=Path, nargs='?', default=ROOT/'index.html')
    parser.add_argument('--without-attestation', action='store_true')
    args = parser.parse_args()
    if args.mode == 'normalize': normalize(args.html)
    elif args.mode == 'interface': print(interface_hash(args.html.read_text(encoding='utf-8-sig')))
    else: validate(args.html, not args.without_attestation)
