"""No-model watchdog. A single GitHub issue is opened/updated only on incidents."""
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import datetime as dt
import json
import os
import urllib.request
from run_status import build
from pathlib import Path

TITLE = 'Карта 2.1: требуется внимание оператора'


def api(path, method='GET', data=None):
    request = urllib.request.Request('https://api.github.com/repos/'+os.environ['GITHUB_REPOSITORY']+'/'+path,
        data=json.dumps(data).encode() if data is not None else None, method=method,
        headers={'Authorization': 'Bearer '+os.environ['GH_TOKEN'], 'Accept': 'application/vnd.github+json'})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


if __name__ == '__main__':
    data = build(Path('.'))
    issues = data['issues'][:]
    runs = api('actions/workflows/screen-index.yml/runs?per_page=5')['workflow_runs']
    latest = next((r for r in runs if r['status']=='completed'), None)
    if not latest or latest['conclusion'] != 'success':
        issues.append('Последняя завершённая сборка индекса/календаря неуспешна')
    pages = api('actions/workflows/deploy-pages.yml/runs?per_page=5')['workflow_runs']
    completed = next((r for r in pages if r['status']=='completed'), None)
    if not completed or completed['conclusion'] != 'success':
        issues.append('Последняя завершённая публикация Pages неуспешна')
    matches = [i for i in api('issues?state=open&per_page=100') if i['title']==TITLE and 'pull_request' not in i]
    body = 'Часовой пояс: Europe/Amsterdam.\n\n'+'\n'.join('- '+i for i in issues)
    body += '\n\nКарта: https://luxtendebant-ux.github.io/Sanctions_map_v.2.1/\nПроверка: '+data['checked_at']
    if issues:
        if matches:
            # Do not generate hourly notification noise for an unchanged incident.
            old = matches[0]['body'].split('\nПроверка:')[0]
            if old != body.split('\nПроверка:')[0]:
                api('issues/'+str(matches[0]['number']), 'PATCH', {'body': body})
        else:
            api('issues', 'POST', {'title': TITLE, 'body': body})
    else:
        for issue in matches:
            api('issues/'+str(issue['number']), 'PATCH', {'state': 'closed', 'state_reason': 'completed'})
    print(json.dumps({'issues': issues, 'notifications': bool(issues)}, ensure_ascii=False))
