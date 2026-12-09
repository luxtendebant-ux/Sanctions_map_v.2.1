"""Public feeds, local-only perimeter matching, durable opaque signals. Never sends mail."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import urllib.request
import xml.etree.ElementTree as ET

FEEDS={
 'OFAC':'https://ofac.treasury.gov/rss.xml',
 'FCDO':'https://www.gov.uk/government/organisations/foreign-commonwealth-development-office.atom',
 'Interfax':'https://www.interfax.ru/rss.asp',
 'RBC':'https://rssexport.rbc.ru/rbcnews/news/30/full.rss',
 'NewsEN':'https://news.google.com/rss/search?q=sanctions&hl=en-US&gl=US&ceid=US:en',
 'NewsRU':'https://news.google.com/rss/search?q=%D1%81%D0%B0%D0%BD%D0%BA%D1%86%D0%B8%D0%B8&hl=ru&gl=RU&ceid=RU:ru',
}

def load(path,default):
    return json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else default

def pending(root):
    state=load(root/'private-news-state.json',{})
    receipts=load(root/'private-news-receipts.json',{'items':[]})['items']
    done={x['hit_id'] for x in receipts if x.get('status') in ('excluded','historical','false_positive') or x.get('status')=='sent' and x.get('gmail_message_id')}
    return [h['hit_id'] for h in state.get('hits',[]) if h['hit_id'] not in done]

def fetch(item):
    source,url=item
    try:
        q=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0 (cm21-public-feed-reader)'})
        with urllib.request.urlopen(q,timeout=12) as response:raw=response.read(5_000_001)
        if len(raw)>5_000_000:raise ValueError('Feed size')
        doc=ET.fromstring(raw);articles=[]
        for node in list(doc.iter()):
            if node.tag.rsplit('}',1)[-1] not in ('item','entry'):continue
            fields={};link=''
            for child in node:
                tag=child.tag.rsplit('}',1)[-1]
                if tag=='link':link=child.attrib.get('href') or child.text or link
                if tag in ('title','description','summary','pubDate','published','updated'):fields[tag]=' '.join(child.itertext())
            if not link.startswith(('https://','http://')):continue
            title=fields.get('title','')
            articles.append({'article_id':hashlib.sha256((source+'|'+link+'|'+title).encode()).hexdigest(),
                'source_id':source,'url':link,'title':title,'summary':(fields.get('description') or fields.get('summary',''))[:5000],
                'published_at':fields.get('pubDate') or fields.get('published') or fields.get('updated')})
            if len(articles)>=200:break
        return source,{'ok':True,'articles':articles}
    except Exception as error:return source,{'ok':False,'error_type':type(error).__name__,'articles':[]}

def check(root,checked_at,atomic):
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:feeds=dict(pool.map(fetch,FEEDS.items()))
    articles=[a for f in feeds.values() for a in f['articles']]
    runtime=load(root/'runtime-paths.json',{})
    node=shutil.which('node') or runtime.get('node')
    env={**os.environ,'CM21_LOCAL_ROOT':str(root)}
    old=load(root/'private-news-state.json',{});hits={x['hit_id']:x for x in old.get('hits',[])}
    ok=False
    try:
        if not node or not Path(node).is_file():raise FileNotFoundError('Node runtime unavailable')
        process=subprocess.run([node,str(root/'private_news_screen.cjs')],input=json.dumps(articles),
            text=True,capture_output=True,env=env,timeout=30,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        batch=json.loads(process.stdout)['hits'] if process.returncode==0 else None
        ok=isinstance(batch,list)
        for hit in batch or []:
            if hit['hit_id'] not in hits:hits[hit['hit_id']]={**hit,'first_seen':checked_at}
    except (OSError,subprocess.TimeoutExpired,KeyError,ValueError,TypeError):pass
    state={'checked_at':checked_at,'screening_ok':ok,'coverage':'configured_feeds_only' if ok and all(f['ok'] for f in feeds.values()) else 'partial',
        'sources':{s:{'ok':f['ok'],'articles':len(f['articles']),'error_type':f.get('error_type')} for s,f in feeds.items()},
        'hits':list(hits.values()),'no_global_negative_conclusion':True}
    atomic(root/'private-news-state.json',state)
    return {'private_news_hit_ids':pending(root),'news_unavailable':[s for s,f in feeds.items() if not f['ok']],
        'news_screening_ok':ok}
