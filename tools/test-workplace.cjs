'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs/promises'),vm=require('node:vm');
const AI=require('./workplace-ai.cjs'),{contextFor}=require('./workplace-bridge.cjs');
test('provider-specific system messages, authentication and thinking',()=>{
 const c=AI.defaults(),q=c.providers.qwen;q.key='synthetic-key';let r=AI.request('qwen',q,'SYSTEM','USER');
 assert.equal(r.headers.Authorization,'Bearer synthetic-key');assert.equal(r.body.messages[0].role,'system');assert.equal(r.body.enable_thinking,true);assert.equal(r.body.thinking_budget,16384);
 r=AI.request('yandex',{...c.providers.yandex,key:'synthetic',folder:'folder-id'},'S','U');assert.equal(r.headers.Authorization,'Api-Key synthetic');assert.equal(r.headers['OpenAI-Project'],'folder-id');assert.equal(r.body.model,'gpt://folder-id/aliceai-llm');assert.equal(r.body.enable_thinking,undefined);
 r=AI.request('anthropic',{...c.providers.anthropic,key:'synthetic'},'S','U');assert.equal(r.url,'https://api.anthropic.com/v1/messages');assert.equal(r.body.system,'S');assert.equal(r.body.messages.length,1);
 r=AI.request('ollama',c.providers.ollama,'S','U');assert.equal(r.body.options.num_ctx,65536);assert.equal(r.body.think,true);
 assert.throws(()=>AI.request('custom',{...q,base:'http://untrusted.example'},'',''),/HTTPS/);
});
test('SSE survives UTF-8 chunks, separates reasoning and records usage',async()=>{
 const raw='data: '+JSON.stringify({choices:[{delta:{reasoning_content:'hidden',content:'Ответ'}}]})+'\n\ndata: '+JSON.stringify({choices:[],usage:{prompt_tokens:12,completion_tokens:50}})+'\n\ndata: [DONE]\n';
 const bytes=Buffer.from(raw);let index=0;
 const fetchImpl=async()=>new Response(new ReadableStream({pull(ctl){if(index>=bytes.length){ctl.close();return;}ctl.enqueue(bytes.subarray(index,index+3));index+=3;}}),{headers:{'Content-Type':'text/event-stream'}});
 const r=await AI.call(AI.defaults(),'qwen','S','U',{fetchImpl});assert.equal(r.text,'Ответ');assert.equal(r.usage.input_tokens,12);assert.equal(r.usage.output_tokens,50);assert(!r.text.includes('hidden'));
});
test('Anthropic stream and Ollama NDJSON are parsed',async()=>{
 for(const [id,body,type] of [
 ['anthropic','data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"done"}}\n\ndata: {"type":"message_delta","delta":{"stop_reason":"max_tokens"},"usage":{"output_tokens":10}}\n','text/event-stream'],
 ['ollama','{"message":{"content":"done","thinking":"hidden"}}\n{"done":true,"eval_count":10}\n','application/x-ndjson']]){
 const r=await AI.call(AI.defaults(),id,'S','U',{fetchImpl:async()=>new Response(body,{headers:{'Content-Type':type}})});assert.equal(r.text,'done');assert.equal(r.usage.output_tokens,10);if(id==='anthropic')assert.equal(r.truncated,true);
 }
});
test('HTTP errors never echo provider error bodies or credentials',async()=>{
 await assert.rejects(AI.call(AI.defaults(),'qwen','','',{fetchImpl:async()=>new Response('sensitive-provider-body',{status:401})}),e=>e.message.includes('401')&&!e.message.includes('sensitive'));
});
test('source context excludes private fields and limits selected cards',()=>{
 const map={sections:[{items:[{title:'OFAC licence',desc:'Oil',source:{url:'https://ofac.treasury.gov'}}]}],restricted:{title:'private',desc:'OFAC'},watchlist:[{title:'private',desc:'OFAC'}]};
 const ctx=contextFor(map,'OFAC',1);assert(ctx.includes('OFAC licence'));assert(!ctx.includes('private'));assert.equal(contextFor(map,'unmatched'), '');
});
test('browser core is the exact shared transport and every script parses',async()=>{
 const html=await fs.readFile(require('node:path').join(__dirname,'../index.html'),'utf8'),core=await fs.readFile(require('node:path').join(__dirname,'workplace-ai.cjs'),'utf8');
 assert(html.replace(/\r\n/g,'\n').includes(core.trim().replace(/\r\n/g,'\n')));for(const m of html.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/g)){if(!m[0].includes('application/json'))new vm.Script(m[1]);}
 assert(html.includes('data-t="telegram"'));assert(html.includes('WORKPLACE')||html.includes('cm21-workplace'));assert(!html.includes('callClaude('));
});

test('Telegram rejects groups, bots and unlisted users',()=>{
 const {allowedMessage}=require('./workplace-bridge.cjs'),users=['123'];
 assert(allowedMessage({chat:{type:'private'},from:{id:123}},users));
 assert(!allowedMessage({chat:{type:'group'},from:{id:123}},users));
 assert(!allowedMessage({chat:{type:'private'},from:{id:999}},users));
 assert(!allowedMessage({chat:{type:'private'},from:{id:123,is_bot:true}},users));
 assert(!allowedMessage({},users));
});
test('local bridge bypasses browser CORS proxy requirement for Yandex',async()=>{
 const cfg=AI.defaults();cfg.providers.yandex.folder='test';cfg.providers.yandex.key='synthetic';
 const r=await AI.call(cfg,'yandex','S','U',{direct:true,fetchImpl:async()=>new Response(JSON.stringify({choices:[{message:{content:'ok'}}]}),{headers:{'Content-Type':'application/json'}})});
 assert.equal(r.text,'ok');
});

test('local source proxy rejects credentials, private hosts and non-HTTPS',()=>{
 const {officialURL}=require('./workplace-bridge.cjs');
 assert(officialURL('https://ofac.treasury.gov/recent-actions'));
 for(const u of ['http://ofac.treasury.gov','https://127.0.0.1','https://evil.example/?x=treasury.gov','https://treasury.gov.evil.example','https://user:pass@ofac.treasury.gov','https://ofac.treasury.gov:9000'])assert(!officialURL(u));
});
