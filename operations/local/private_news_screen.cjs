// Local-only matching. Public articles enter on stdin; private names never leave this process.
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto'),cp=require('node:child_process');
const normal=s=>String(s||'').normalize('NFKC').toLowerCase().replace(/ё/g,'е').replace(/[^a-zа-я0-9]/g,'');
function matches(entities,articles,sign){
  const found=[];
  for(const a of articles){
    const text=String(a.title||'')+' '+String(a.summary||'');
    if(!/санкци|включ.{0,30}спис|sanction|designat|blacklist|asset.freeze/i.test(text))continue;
    const hay=normal(text);
    for(const entity of entities){
      const names=[entity.name,...entity.aliases||[]].map(n=>String(n).replace(/^(?:ООО|АО|ПАО)\s*/iu,''));
      const exact=names.some(n=>normal(n).length>=8&&hay.includes(normal(n)));
      const brand=entity.brand&&/(?:^|[^а-яa-z0-9])(?:инк|ink)(?:$|[^а-яa-z0-9])/iu.test(text);
      if(!exact&&!brand)continue;
      const ref=sign(normal(entity.name));
      found.push({hit_id:sign(ref+'|'+a.article_id),entity_ref:ref,article_id:a.article_id,
        source_id:a.source_id,source_url:a.url,published_at:a.published_at||null,classification:'unverified_news_signal'});
    }
  }
  return found;
}
module.exports={normal,matches};
if(require.main===module){try{
  const root=process.env.CM21_LOCAL_ROOT||__dirname;
  const runtime=JSON.parse(fs.readFileSync(path.join(root,'runtime-paths.json'),'utf8'));
  const html=cp.execFileSync(runtime.git,['-C',path.join(root,'../repo-remote'),'show','main:index.html'],{maxBuffer:12e6,windowsHide:true}).toString();
  const spec=JSON.parse(html.match(/const\s+RESTRICTED_ENCRYPTED\s*=\s*(\{[^;]+\})\s*;/)[1]);
  const password=fs.readFileSync(path.join(process.env.CM_KEY_DIR||'C:/Users/admin/Documents/Codex/work/cm-key','cm-key.txt'),'utf8').trim();
  const packed=Buffer.from(spec.ciphertext,'base64'),key=crypto.pbkdf2Sync(password,Buffer.from(spec.salt,'base64'),spec.iterations,32,'sha256');
  const decipher=crypto.createDecipheriv('aes-256-gcm',key,Buffer.from(spec.iv,'base64'));decipher.setAuthTag(packed.subarray(-16));
  const plain=Buffer.concat([decipher.update(packed.subarray(0,-16)),decipher.final()]);
  const data=JSON.parse(plain.toString());plain.fill(0);key.fill(0);
  if(data.scopePolicy?.schema!=='cm21-private-scope/2')throw Error('Approved perimeter required');
  const articles=JSON.parse(fs.readFileSync(0,'utf8'));
  if(!Array.isArray(articles)||articles.length>1500)throw Error('Invalid public article batch');
  const hits=matches(data.watchlist.entities,articles,v=>crypto.createHmac('sha256',password).update(v).digest('hex'));
  console.log(JSON.stringify({hits,subjects:data.watchlist.entities.length}));
}catch{console.error('Private news screening unavailable; no negative conclusion');process.exitCode=1;}}
