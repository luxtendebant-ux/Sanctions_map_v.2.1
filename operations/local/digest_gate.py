"""Cheap event gate; no model, mailbox, keys, or decrypted data are accessed."""
import datetime as dt
import hashlib
import json
from pathlib import Path
import urllib.request
import os
import tempfile
import time

ROOT=Path(__file__).resolve().parent
SITE='https://luxtendebant-ux.github.io/Sanctions_map_v.2.1/'
RAW='https://raw.githubusercontent.com/luxtendebant-ux/Sanctions_map_v.2.1/main/'


def get(url):
    request=urllib.request.Request(url,headers={'Cache-Control':'no-cache','User-Agent':'cm21-event-gate/1'})
    with urllib.request.urlopen(request,timeout=45) as response:
        return json.load(response)


def load(path,default):
    return json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else default


def atomic(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,temporary=tempfile.mkstemp(prefix=path.name+'.',suffix='.tmp',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as stream:
            json.dump(data,stream,ensure_ascii=False,indent=1)
            stream.write('\n');stream.flush();os.fsync(stream.fileno())
        for attempt in range(8):
            try:
                os.replace(temporary,path)
                break
            except PermissionError:
                if attempt==7:raise
                # Windows briefly denies concurrent rename/open operations.
                time.sleep(0.01*(attempt+1))
    finally:
        if os.path.exists(temporary):os.unlink(temporary)


def semantic(data):
    cards=[]
    for group in ('sections','exportControl','russianMeasures','enforcement','fatcaCards'):
        for section in data.get(group,[]):
            for item in section['items']:
                # Metadata-only edits do not invoke a model.
                cards.append([group,section['id'],{k:item.get(k) for k in ('title','status','desc','detail','source','digest')}])
    return hashlib.sha256(json.dumps(cards,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def check(initialize=False):
    statepath=ROOT/'digest-dispatch-state.json'
    state=load(statepath,{})
    queue=get(RAW+'digest-queue.json')['items']
    public=get(SITE+'map-data-open.json')
    receipts=load(ROOT/'digest-event-receipts.json',{'items':[]})['items']
    done={x['event_id'] for x in receipts if x.get('status') in ('sent','excluded','baseline') and
          (x.get('status')!='sent' or x.get('gmail_message_id'))}
    pending=load(ROOT/'sanctions-digest-monitor-state.json',{}).get('delivery_pending',[])
    if initialize:
        # Existing records are a baseline, never falsely labelled as delivered.
        receipts += [{'event_id':x['event_id'],'status':'baseline','reason':'Existing queue at installation; not a delivery receipt'} for x in queue if x['event_id'] not in done]
        atomic(ROOT/'digest-event-receipts.json',{'items':receipts})
        state['semantic_sha256']=semantic(public)
        atomic(statepath,state)
        return {'changed':False,'initialized':True,'baseline_records':len(queue)}
    ids=[x['event_id'] for x in queue if x['event_id'] not in done]
    changed=bool(ids or pending or semantic(public)!=state.get('semantic_sha256'))
    return {'changed':changed,'event_ids':ids,'delivery_pending':len(pending),
            'semantic_sha256':semantic(public),'checked_at':dt.datetime.now(dt.timezone.utc).isoformat()}


if __name__=='__main__':
    import sys
    print(json.dumps(check('--initialize' in sys.argv),ensure_ascii=False))
