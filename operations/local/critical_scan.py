"""Bounded public critical-signal scan. No model, private keys, map writes or mail."""
import argparse
import concurrent.futures
import datetime as dt
import email.utils
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
from digest_gate import atomic,load

ZONE=ZoneInfo('Europe/Amsterdam')
SCOPE=['executive-summary','export-control','russian-measures','bringing-to-justice']
OFFICIAL={
 'OFAC':'https://ofac.treasury.gov/rss.xml',
 'FCDO':'https://www.gov.uk/guidance/russia-list-of-designations-and-sanctions-notices',
 'OFSI':'https://www.gov.uk/government/collections/ofsi-general-licences',
 'Council':'https://www.consilium.europa.eu/en/policies/sanctions-against-russia/timeline-sanctions-against-russia/',
 'BIS':'https://www.bis.gov/news-updates',
 'DOJ':'https://www.justice.gov/news',
 'EPPO':'https://www.eppo.europa.eu/media_en',
 'Russia-publication':'http://publication.pravo.gov.ru/documents/government/weekly',
 'Russia-government':'http://government.ru/news/' }
MEDIA={
 'BBC':'https://feeds.bbci.co.uk/news/world/rss.xml',
 'FT':'https://www.ft.com/world?format=rss',
 'Guardian':'https://www.theguardian.com/world/russia/rss',
 'Reuters':'https://www.reutersagency.com/feed/',
 'Interfax':'https://www.interfax.ru/rss.asp',
 'RBC':'https://rssexport.rbc.ru/rbcnews/news/30/full.rss',
 'TASS':'https://tass.ru/rss/v2.xml',
 'Kommersant':'https://www.kommersant.ru/RSS/news.xml',
 'Leading-media-EN':'https://news.google.com/rss/search?q=Russia+sanctions+export+control&hl=en-US&gl=US&ceid=US:en',
 'Leading-media-RU':'https://news.google.com/rss/search?q=%D0%A0%D0%BE%D1%81%D1%81%D0%B8%D1%8F+%D1%81%D0%B0%D0%BD%D0%BA%D1%86%D0%B8%D0%B8+%D1%8D%D0%BA%D1%81%D0%BF%D0%BE%D1%80%D1%82&hl=ru&gl=RU&ceid=RU:ru'}
LEADING=re.compile(r'Reuters|Associated Press|AP News|Financial Times|Bloomberg|BBC|Guardian|Wall Street Journal|РБК|ТАСС|Интерфакс|Коммерсант|Ведомости',re.I)
RELEVANT=re.compile(r'russia|russian|росси|РФ\b|\bNIS\b|Lukoil|Rosneft|СУГ|helium|lithium|rare earth|semiconductor|dual.use|гелий|литий|редкозем|двойн|отмыван|bribery|money laundering',re.I)
MATERIAL=re.compile(r'designat|blacklist|sanctions? (?:package|against|on)|asset.freez|ban\b|prohibit|revok|suspend|general licen|final rule|denial order|convict|sentenc|indict|criminal charg|billion|санкци|запрет|блокиров|включ.{0,30}спис|лицензи|приговор|уголовн|миллиард|млрд',re.I)
SPECULATION=re.compile(r'\b(?:might|could|considering|proposed|proposal|draft|rumou?r)\b|обсужд|предложен|может|возможн|слух',re.I)
PLANNED=re.compile(r'\b(?:may|will|would|expects?|expected|plans?)\b|ожида|намерен|утвердят|примет|представит|продолжит работу|согласилась|пообещал',re.I)
COMPLIANCE=re.compile(r'sanction|export.{0,30}(?:ban|control|restrict)|general licen|asset.freez|OFAC|OFSI|BIS\b|FCPA|bribery|money.launder|санкци|экспорт.{0,30}(?:запрет|огранич|контрол)|запрет.{0,30}(?:вывоз|экспорт)|генеральн.{0,15}лиценз|отмыван|взят|обход.{0,20}(?:санкц|огранич)',re.I)

def sha(value):return hashlib.sha256(value.encode('utf-8')).hexdigest()
def canonical(url):
 p=urllib.parse.urlsplit(url)
 q=urllib.parse.parse_qsl(p.query,keep_blank_values=True)
 return urllib.parse.urlunsplit((p.scheme.lower(),p.netloc.lower(),p.path,urllib.parse.urlencode([(k,v) for k,v in q if not k.lower().startswith(('utm_','fbclid','gclid'))]),''))

def stamp(value):
 if not value:return None
 try:d=dt.datetime.fromisoformat(value.strip().replace('Z','+00:00'))
 except ValueError:
  try:d=email.utils.parsedate_to_datetime(value)
  except (ValueError,TypeError,OverflowError):return None
 return (d.replace(tzinfo=dt.timezone.utc) if d.tzinfo is None else d).astimezone(dt.timezone.utc)

def critical(title,snippet=''):
 text=title+' '+snippet
 return bool(RELEVANT.search(text) and COMPLIANCE.search(text) and MATERIAL.search(text) and not SPECULATION.search(title) and not PLANNED.search(title) and not re.search(r'онлайн|live updates',title,re.I))

class Links(HTMLParser):
 def __init__(self,base):super().__init__();self.base=base;self.skip=0;self.link=None;self.links=[];self.parts=[]
 def handle_starttag(self,tag,attrs):
  a=dict(attrs)
  if tag in ('script','style','nav','header','footer','svg'):self.skip+=1
  if tag=='a' and not self.skip and a.get('href'):self.link=[urllib.parse.urljoin(self.base,a['href']),[]]
 def handle_endtag(self,tag):
  if tag in ('script','style','nav','header','footer','svg'):self.skip=max(0,self.skip-1)
  if tag=='a' and self.link:
   url,parts=self.link;title=' '.join(' '.join(parts).split())
   if title and url.startswith(('http://','https://')):self.links.append({'url':url,'title':title,'snippet':'','published':None})
   self.link=None
 def handle_data(self,value):
  if not self.skip:
   self.parts.append(value)
   if self.link:self.link[1].append(value)

def entries(raw,url):
 try:
  doc=ET.fromstring(raw);out=[]
  for node in doc.iter():
   if node.tag.rsplit('}',1)[-1] not in ('item','entry'):continue
   fields={};link=''
   for child in node:
    tag=child.tag.rsplit('}',1)[-1]
    if tag=='link':link=child.attrib.get('href') or child.text or link
    elif tag in ('title','description','summary','pubDate','published','updated','source'):fields[tag]=' '.join(child.itertext())
   if link.startswith(('http://','https://')):
    out.append({'url':link,'title':fields.get('title','')[:700],'snippet':re.sub('<[^>]+>',' ',fields.get('description',fields.get('summary','')))[:1400],'published':fields.get('pubDate') or fields.get('published') or fields.get('updated'),'publisher':fields.get('source','')})
  if out:return out
 except ET.ParseError:pass
 charset=re.search(br'charset=["\x27]?([\w-]+)',raw[:4096],re.I)
 encoding=charset.group(1).decode('ascii') if charset else 'utf-8'
 p=Links(url);p.feed(raw.decode(encoding,errors='replace'))
 return p.links

def read_public(root):
 import sys
 sys.path.insert(0,str(root/'repo-remote/.github/screen'))
 from export_open_map import read_public_fields
 # Read only committed public data, never a writer's in-progress HTML.
 import subprocess
 raw=subprocess.check_output(['git','-C',str(root/'repo-remote'),'show','HEAD:index.html'])
 return read_public_fields(raw.decode('utf-8'))

def sources_from(public):
 result=[{'name':n,'url':u,'level':'A','kind':'index'} for n,u in OFFICIAL.items()]
 registry=[i for g in public['sourceRegistry'].get('groups',[]) for i in g.get('items',[])]
 selected=[]
 for item in registry:
  url=item.get('url','');name=item.get('name','')
  if item.get('level') not in ('A','A/B') or not url.startswith(('http://','https://')):continue
  if re.search(r'\.pdf(?:\?|$)|\.xlsx?(?:\?|$)|/document/\d|/FR-\d|/eli/|/202\d/\d+/(?:oj|eng)',url,re.I):continue
  if not re.search(r'санк|экспорт|лиценз|правитель|BIS|OFAC|OFSI|DOJ|суд|пошлин|NIS|enforcement',name,re.I):continue
  selected.append({'name':name[:180],'url':url,'level':'A','kind':'registry'})
 # General current indices plus recently reviewed issuer/authority pages; historical
 # fixed acts remain in the full audit, not twice-daily downloads.
 selected=selected[:10]
 result+=selected+[{'name':n,'url':u,'level':'C','kind':'media'} for n,u in MEDIA.items()]
 unique={}
 for x in result:unique.setdefault(canonical(x['url']),x)
 return list(unique.values()),len(registry)

def fetch(source,cache,opener=None):
 opener=opener or urllib.request.urlopen;key=sha(canonical(source['url']));path=cache/(key+'.json');old=load(path,{})
 headers={'User-Agent':'Mozilla/5.0 (cm21-critical-scan/1)'}
 if old.get('etag'):headers['If-None-Match']=old['etag']
 if old.get('last_modified'):headers['If-Modified-Since']=old['last_modified']
 try:
  parsed=urllib.parse.urlsplit(source['url'])
  request_url=urllib.parse.urlunsplit((parsed.scheme,parsed.netloc,urllib.parse.quote(parsed.path,safe='/%:@'),urllib.parse.quote(parsed.query,safe='=&%:+,/?'),''))
  with opener(urllib.request.Request(request_url,headers=headers),timeout=6) as response:
   parts=[];count=0;start=time.monotonic()
   while True:
    block=getattr(response,'read1',response.read)(16384)
    if not block:break
    parts.append(block);count+=len(block)
    if count>1_500_000 or time.monotonic()-start>12:raise ValueError('Bounded public scan exceeded')
   raw=b''.join(parts);items=entries(raw,source['url'])
   if source['kind']=='registry' and b'%PDF' not in raw[:20]:
    page=Links(source['url']);page.feed(raw.decode('utf-8',errors='replace'))
    text=' '.join(' '.join(page.parts).split())
    material=' '.join(s for s in re.split(r'(?<=[.!?。])\s+',text) if MATERIAL.search(s))[:4000]
    if critical(source['name'],material):items.append({'url':source['url'],'title':source['name'],'snippet':material,'published':None})
   if not items:raise ValueError('No readable public entries')
   value={'items':items[:250],'etag':response.headers.get('ETag'),'last_modified':response.headers.get('Last-Modified')}
   atomic(path,value)
   return {**source,'ok':True,'http_status':response.status,'items':value['items']}
 except urllib.error.HTTPError as error:
  code=error.code;error.close()
  if code==304 and old.get('items'):return {**source,'ok':True,'http_status':304,'items':old['items']}
  return {**source,'ok':False,'error_type':'HTTPError','http_status':code,'items':[]}
 except Exception as error:return {**source,'ok':False,'error_type':type(error).__name__,'items':[]}

def latest_slot(now):
 local=now.astimezone(ZONE)
 for day in [local.date(),local.date()-dt.timedelta(days=1)]:
  for hour in [19,4]:
   candidate=dt.datetime.combine(day,dt.time(hour),ZONE)
   if candidate<=local:return candidate.isoformat()

def merge_candidates(state,queue,results,now,known_urls=None):
 seen=dict(state.get('seen',{}));items=dict(queue.get('items',{}));observed=set(state.get('observed_sources',[]));known_urls=known_urls or set()
 added=0
 for source in results:
  if not source['ok']:continue
  source_key=canonical(source.get('url',source['name']));cold=source_key not in observed;observed.add(source_key)
  for entry in source['items']:
   url=canonical(entry['url']);title=' '.join(entry['title'].split());snippet=' '.join(entry.get('snippet','').split())
   if source['name'].startswith('Leading-media-') and not LEADING.search(entry.get('publisher','')):continue
   event_id=sha(url+'|'+title+'|'+snippet);published=stamp(entry.get('published'))
   is_new=event_id not in seen;seen[event_id]=now.isoformat()
   recent=published is not None and dt.timedelta(0)<=now-published<=dt.timedelta(hours=30)
   if not is_new or not critical(title,snippet):continue
   # Cold-start old/undated headlines form an observed baseline, never a task flood.
   if cold and (not recent or url in known_urls):continue
   if published is not None and (now-published>dt.timedelta(hours=30) or published-now>dt.timedelta(minutes=5)):continue
   if event_id in items:continue
   items[event_id]={'event_id':event_id,'status':'pending','title':title,'url':url,'snippet':snippet[:1000],'source':source['name'],'source_level':source['level'],'published_at':published.isoformat() if published else None,'observed_at':now.isoformat(),'scope':SCOPE,'signal_only':True};added+=1
 return {'schema':'cm21-critical-scan/1','initialized':True,'observed_sources':sorted(observed),'seen':seen,'last_checked_at':now.isoformat()}, {'schema':'cm21-critical-queue/1','items':items},added

def scan(root,force=False,now=None):
 now=now or dt.datetime.now(dt.timezone.utc);base=root/'.codex';state_path=base/'critical-scan-state.json';state=load(state_path,{})
 slot=latest_slot(now)
 if not force and state.get('last_slot')==slot:return {'scanned':False,'reason':'slot_cached','slot':slot,'model_called':False}
 public=read_public(root);sources,total=sources_from(public);cache=base/'critical-source-cache';cache.mkdir(parents=True,exist_ok=True)
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(lambda s:fetch(s,cache),sources))
 known=set()
 for group in ['sections','exportControl','russianMeasures','enforcement']:
  for sec in public[group]:
   for card in sec['items']:
    url=card.get('source',{}).get('url')
    if url:known.add(canonical(url))
 from critical_update import queue_lock
 queue_path=base/'critical-update-queue.json'
 with queue_lock(root):
  queue=load(queue_path,{'items':{}})
  state,queue,added=merge_candidates(state,queue,results,now,known)
  atomic(queue_path,queue)
 if any(x['ok'] for x in results):state['last_slot']=slot
 if len(state['seen'])>50000:state['seen']=dict(sorted(state['seen'].items(),key=lambda x:x[1])[-50000:])
 report={'checked_at':now.astimezone(ZONE).isoformat(timespec='seconds'),'slot':slot,'scanned':True,'registry_entries_read':total,'source_count':len(results),'available':sum(x['ok'] for x in results),'unavailable':[{'source':x['name'],'error_type':x.get('error_type'),'http_status':x.get('http_status')} for x in results if not x['ok']],'new_candidates':added,'pending':sum(x['status']=='pending' for x in queue['items'].values()),'model_called':False,'coverage':'partial' if any(not x['ok'] for x in results) else 'configured_sources','not_a_legal_audit':True}
 report['retry_required']=not any(x['ok'] for x in results)
 atomic(state_path,state);atomic(base/'critical-scan-health.json',report)
 return report

if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);p.add_argument('--force',action='store_true');a=p.parse_args()
 # Only this scanner/its receipts touch these service caches; serialize with
 # Windows byte-range lock. No map writer lease is held during network reads.
 from critical_update import queue_lock
 (a.root/'.codex').mkdir(parents=True,exist_ok=True)
 with queue_lock(a.root,'critical-scan.lock'):
   result=scan(a.root.resolve(),a.force);print(json.dumps(result,ensure_ascii=False))
   if result.get('retry_required'):raise SystemExit(2)
