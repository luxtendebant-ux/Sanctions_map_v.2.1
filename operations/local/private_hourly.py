"""At most hourly private check; no model and no outbound private queries."""
import concurrent.futures
import datetime as dt
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess
import urllib.error
import urllib.request
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from digest_gate import atomic,load,RAW
from private_news import check as check_news, pending as news_pending

ROOT=Path(__file__).resolve().parent
SOURCES={
 'AU':'https://www.dfat.gov.au/international-relations/security/sanctions/consolidated-list',
 'JP':'https://www.mof.go.jp/policy/international_policy/gaitame_kawase/gaitame/economic_sanctions/list.html',
 'NZ':'https://www.mfat.govt.nz/en/countries-and-regions/europe/ukraine/russian-invasion-of-ukraine/sanctions/russia-sanctions-register',
 'BIS':'https://www.bis.gov/regulations/ear/744',
 'EU_833':'https://eur-lex.europa.eu/eli/reg/2014/833',
}


class Visible(HTMLParser):
    def __init__(self):super().__init__();self.skip=0;self.parts=[]
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style','svg'):self.skip+=1
        if tag=='a' and not self.skip:
            href=dict(attrs).get('href','')
            if re.search(r'\.pdf|\.csv|\.xlsx|consol|sanction|gaitame',href,re.I):self.parts.append(href)
    def handle_endtag(self,tag):
        if tag in ('script','style','svg')and self.skip:self.skip-=1
    def handle_data(self,data):
        if not self.skip:self.parts.append(data)


def signal(item):
    key,url=item
    try:
        request=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0 (cm21-private-monitor)'})
        with urllib.request.urlopen(request,timeout=12)as response:raw=response.read(5_000_001)
        if len(raw)>5_000_000:raise ValueError('size')
        parser=Visible();parser.feed(raw.decode('utf-8','replace'))
        text=' '.join(parser.parts)
        text=re.sub(r'Current from the\s+eCFR\s+as of.*?(?:EST|EDT)','',text,flags=re.I)
        text=re.sub(r'\s+',' ',text).strip()
        if len(text)<80:raise ValueError('Empty or incomplete source page')
        return key,{'ok':True,'sha256':hashlib.sha256(text.encode()).hexdigest()}
    except Exception as error:return key,{'ok':False,'error_type':type(error).__name__}


def pending(state):
    screen=load(ROOT/'private-screen-state.json',{})
    receipts=load(ROOT/'private-alert-receipts.json',{'items':[]})['items']
    done={x['hit_id']for x in receipts if x.get('status') in ('historical_confirmed','false_positive','baseline_preexisting')or x.get('status')=='sent'and x.get('gmail_message_id')}
    hits=[x['hit_id']for x in screen.get('hits',[])if x['hit_id']not in done]
    acks=load(ROOT/'private-source-acks.json',{})
    changes=[key for key,sha in state.get('pending_source_changes',{}).items()if acks.get(key)!=sha]
    news_hits=news_pending(ROOT)
    news_missing=['NEWS:'+s for s in state.get('news_unavailable',[])]
    news_ok=state.get('news_screening_ok',False)
    return {'private_hit_ids':hits,'private_source_changes':changes,'private_changed':bool(hits or changes or news_hits), 'private_news_hit_ids':news_hits,
            'coverage':state.get('coverage','not_checked') if news_ok and not news_missing else 'partial',
            'unavailable':state.get('unavailable',[])+news_missing,'news_screening_ok':news_ok,'checked_at':state.get('checked_at')}


def check_hourly(force=False):
    statepath=ROOT/'private-hourly-state.json';state=load(statepath,{})
    now=dt.datetime.now(dt.timezone.utc)
    if not force and state.get('checked_at'):
        previous=dt.datetime.fromisoformat(state['checked_at']).astimezone(dt.timezone.utc)
        if previous.replace(minute=0,second=0,microsecond=0)==now.replace(minute=0,second=0,microsecond=0):return pending(state)
    runtime=load(ROOT/'runtime-paths.json',{})
    node=shutil.which('node') or runtime.get('node')
    if not node or not Path(node).is_file():
        raise FileNotFoundError('Node runtime unavailable')
    cache=ROOT/'private-screen-public-index.json'
    headers={'User-Agent':'cm21-private-monitor/1'}
    if state.get('index_etag')and cache.exists():headers['If-None-Match']=state['index_etag']
    index_ok=False;index_fresh=False
    try:
        request=urllib.request.Request(RAW+'screen-index.json',headers=headers)
        try:
            with urllib.request.urlopen(request,timeout=25)as response:
                raw=response.read(16_000_001)
                if len(raw)>16_000_000:raise ValueError('Index size')
                data=json.loads(raw);assert data['schema']=='cm2-screen/1'and len(data['e'])>=20000
                atomic(cache,data);state['index_etag']=response.headers.get('ETag')
        except urllib.error.HTTPError as error:
            if error.code!=304:raise
        result=subprocess.run([node,str(ROOT/'private_screen.cjs'),str(cache)],capture_output=True,text=True,timeout=30,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        index_ok=result.returncode==0
        with urllib.request.urlopen(RAW+'screen-fetch-status.json',timeout=12)as response:feed_health=json.load(response)
        index_fresh=not feed_health.get('unavailable') and now-dt.datetime.fromisoformat(feed_health['checked_at'].replace('Z','+00:00'))<dt.timedelta(hours=3)
        if index_ok:state.pop('index_error_type',None)
    except Exception as error:state['index_error_type']=type(error).__name__
    with concurrent.futures.ThreadPoolExecutor(max_workers=3)as pool:current=dict(pool.map(signal,SOURCES.items()))
    old=state.get('sources',{});changes=state.get('pending_source_changes',{})
    for key,value in current.items():
        if value['ok']:
            if old.get(key,{}).get('sha256') and value['sha256']!=old[key]['sha256']:changes[key]=value['sha256']
            old[key]=value
        else:old[key]={**old.get(key,{}),'ok':False,'error_type':value['error_type']}
    unavailable=[key for key,value in current.items()if not value['ok']]
    state.update(checked_at=now.isoformat(timespec='seconds'),sources=old,pending_source_changes=changes,
                 unavailable=unavailable,index_ok=index_ok,index_fresh=index_fresh,coverage='checked_configured_feeds'if index_ok and index_fresh and not unavailable else 'partial')
    # Failure is explicitly partial; it never becomes a negative screening result.
    state.update(check_news(ROOT,state['checked_at'],atomic))
    atomic(statepath,state)
    return pending(state)


if __name__=='__main__':print(json.dumps(check_hourly('--force'in sys.argv),ensure_ascii=False))
