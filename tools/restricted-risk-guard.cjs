// Closed values and keys are held only in memory. Prints no field names or values.
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const html=fs.readFileSync(process.argv[2]||'index.html','utf8');
const dir=process.env.CM_KEY_DIR;
if(!dir)throw Error('CM_KEY_DIR is required');
const password=fs.readFileSync(path.join(dir,'cm-key.txt'),'utf8').trim();
const spec=JSON.parse(html.match(/const\s+RESTRICTED_ENCRYPTED\s*=\s*(\{[^;]+\})\s*;/)[1]);
const packed=Buffer.from(spec.ciphertext,'base64');
const decipher=crypto.createDecipheriv('aes-256-gcm',crypto.pbkdf2Sync(password,Buffer.from(spec.salt,'base64'),spec.iterations,32,'sha256'),Buffer.from(spec.iv,'base64'));
decipher.setAuthTag(packed.subarray(-16));
const data=JSON.parse(Buffer.concat([decipher.update(packed.subarray(0,-16)),decipher.final()]).toString());
const selected=[];
function walk(value,at=''){
  if(!value||typeof value!=='object')return;
  for(const key of Object.keys(value).sort()){
    const here=at+'/'+key;
    if(/risk|score|rating|шкал|риск|decision|решени/i.test(key))selected.push([here,value[key]]);
    else walk(value[key],here);
  }
}
walk(data);
if(!selected.length)throw Error('No protected risk fields found; manual schema review required');
const digest=crypto.createHmac('sha256',password).update(JSON.stringify(selected)).digest('hex');
const file=path.resolve(__dirname,'../.github/policy/restricted-risk.hmac');
if(!fs.existsSync(file)){
  if(!process.argv.includes('--initialize'))throw Error('Operator baseline missing');
  fs.mkdirSync(path.dirname(file),{recursive:true});fs.writeFileSync(file,digest+'\n');
}else if(fs.readFileSync(file,'utf8').trim()!==digest){
  throw Error('Protected risk scale/decisions changed. Separate explicit operator approval is required; do not publish.');
}
console.log('PASS protected risk scale and operator decisions unchanged');
