// Closed names/identifiers are decrypted only in memory and never sent to a service.
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto'),cp=require('node:child_process');
const ROOT=__dirname,PROJECT=path.dirname(ROOT);
function normalized(value){return String(value||'').normalize('NFKC').toLowerCase().replace(/ё/g,'е').replace(/[^a-zа-я0-9]/g,'');}
function labelledIds(value){return [...String(value||'').matchAll(/(?:ИНН|INN|ОГРН|OGRN|IMO|ОМИ)\s*[:№#-]?\s*(\d{7,15})/gi)].map(m=>m[1]);}
function matchRows(rows,index,sign){
  const cols=index.cols,records=index.e.map(row=>Object.fromEntries(cols.map((c,i)=>[c,row[i]])));
  const byId=new Map(),byName=new Map();
  for(const record of records){
    for(const id of record.x||[]){const n=String(id).replace(/\D/g,'');if(n.length>=7){if(!byId.has(n))byId.set(n,[]);byId.get(n).push(record);}}
    for(const name of [record.n,...record.a||[]]){const n=normalized(name);if(n.length>=8){if(!byName.has(n))byName.set(n,[]);byName.get(n).push(record);}}
  }
  const hits=new Map();
  rows.forEach(row=>{
    const ref=sign(JSON.stringify(row.slice(0,2))),notes=normalized(row[0]+' '+row[1]),found=[];
    for(const id of labelledIds(row[1]))for(const record of byId.get(id)||[])found.push([record,'identifier']);
    const primary=normalized(row[0]);
    for(const record of byName.get(primary)||[])found.push([record,'full_name']);
    // Alias notes may include several writing systems; only full regulator names
    // or aliases of sufficient length are considered, never a partial surname.
    for(const [name,records]of byName)if(notes.includes(name))for(const record of records)found.push([record,'alias_candidate']);
    for(const [record,method]of found){
      const signature=sign(JSON.stringify([ref,record.s,record.i,record.p,record.l,record.n]));
      const id=sign(ref+'|'+record.s+'|'+record.i+'|'+signature);
      hits.set(id,{hit_id:id,entity_ref:ref,source:record.s,record_id:record.i,method,signature});
    }
  });
  return [...hits.values()];
}
function matchEntities(entities,index,sign){
  const alias=value=>normalized(String(value||'').replace(/^(?:ООО|АО|ПАО)\s*/iu,''));
  const records=index.e.map(row=>Object.fromEntries(index.cols.map((c,i)=>[c,row[i]])));
  const hits=new Map();
  for(const entity of entities){
    const ref=sign(normalized(entity.name));
    const names=new Set([entity.name,...entity.aliases||[]].map(alias).filter(n=>n.length>=8));
    const ids=new Set((entity.identifiers||[]).map(x=>String(x).replace(/\D/g,'')).filter(x=>x.length>=7));
    for(const record of records){
      const byId=(record.x||[]).some(x=>ids.has(String(x).replace(/\D/g,'')));
      const byName=[record.n,...record.a||[]].some(n=>names.has(alias(n)));
      if(!byId&&!byName)continue;
      const signature=sign(JSON.stringify([ref,record.s,record.i,record.p,record.l,record.n]));
      const id=sign(ref+'|'+record.s+'|'+record.i+'|'+signature);
      hits.set(id,{hit_id:id,entity_ref:ref,source:record.s,record_id:record.i,method:byId?'identifier':'full_alias',signature});
    }
  }
  return [...hits.values()];
}
function run(indexPath){
  // Read an immutable committed snapshot even while the map writer is working.
  const runtime=JSON.parse(fs.readFileSync(path.join(ROOT,'runtime-paths.json'),'utf8'));
  const html=cp.execFileSync(runtime.git,['-C',path.join(PROJECT,'repo-remote'),'show','main:index.html'],{maxBuffer:12*1024*1024,windowsHide:true}).toString('utf8');
  const spec=JSON.parse(html.match(/const\s+RESTRICTED_ENCRYPTED\s*=\s*(\{[^;]+\})\s*;/)[1]);
  const keyDir=process.env.CM_KEY_DIR||'C:/Users/admin/Documents/Codex/work/cm-key';
  const password=fs.readFileSync(path.join(keyDir,'cm-key.txt'),'utf8').trim();
  const packed=Buffer.from(spec.ciphertext,'base64'),decipher=crypto.createDecipheriv('aes-256-gcm',crypto.pbkdf2Sync(password,Buffer.from(spec.salt,'base64'),spec.iterations,32,'sha256'),Buffer.from(spec.iv,'base64'));
  decipher.setAuthTag(packed.subarray(-16));
  const data=JSON.parse(Buffer.concat([decipher.update(packed.subarray(0,-16)),decipher.final()]).toString());
  const rows=(data.watchlist?.groups||[]).flatMap(g=>g.rows||[]);
  if(!rows.length)throw Error('Missing private screening perimeter');
  const sign=value=>crypto.createHmac('sha256',password).update(value).digest('hex');
  const index=JSON.parse(fs.readFileSync(indexPath,'utf8'));
  if(index.schema!=='cm2-screen/1'||index.e.length<20000)throw Error('Invalid public index');
  const hits=data.scopePolicy?.schema==='cm21-private-scope/2' ? matchEntities(data.watchlist.entities,index,sign) : matchRows(rows,index,sign);
  const file=path.join(ROOT,'private-screen-state.json');
  const previous=fs.existsSync(file)?JSON.parse(fs.readFileSync(file,'utf8')):{};
  const old=new Map((previous.hits||[]).map(h=>[h.hit_id,h]));
  const resolved=fs.existsSync(path.join(ROOT,'private-alert-receipts.json'))?JSON.parse(fs.readFileSync(path.join(ROOT,'private-alert-receipts.json'),'utf8')).items||[]:[];
  const done=new Set(resolved.filter(r=>['historical_confirmed','false_positive','baseline_preexisting'].includes(r.status)||r.status==='sent'&&r.gmail_message_id).map(r=>r.hit_id));
  const pending=hits.filter(h=>!done.has(h.hit_id));
  const checkedAt=new Date().toISOString();
  const state={schema:'cm21-private-screen/1',checked_at:checkedAt,perimeter_hmac:sign(JSON.stringify(rows.map(r=>r.slice(0,2)))),
    entity_count:rows.length,record_count:index.e.length,sources:index.sources.map(s=>({id:s.id,status:s.status,fetched:s.fetched})),
    initial_baseline:!previous.checked_at,hits:hits.map(h=>({...h,first_seen:old.get(h.hit_id)?.first_seen||checkedAt})),
    pending_hits:pending.map(h=>h.hit_id)};
  const temp=file+'.tmp';fs.writeFileSync(temp,JSON.stringify(state,null,1));fs.renameSync(temp,file);
  console.log(JSON.stringify({checked_at:checkedAt,entity_count:rows.length,source_count:index.sources.length,
    candidate_count:pending.length,initial_baseline:state.initial_baseline,complete_global_coverage:false}));
}
module.exports={normalized,labelledIds,matchRows,matchEntities};
if(require.main===module){try{run(process.argv[2]||path.join(PROJECT,'repo-remote/screen-index.json'));}catch{console.error('Private screening failed; no negative conclusion recorded');process.exitCode=1;}}
