/* Shared browser/Telegram provider transport. No credentials in this source. */
(function(root){
'use strict';
const presets={
 qwen:{label:'Qwen3.8 — основная',type:'openai',base:'https://dashscope-intl.aliyuncs.com/compatible-mode/v1',model:'qwen3.8-max',flavor:'dashscope'},
 openrouter:{label:'Qwen3.8 / OpenRouter',type:'openai',base:'https://openrouter.ai/api/v1',model:'qwen/qwen3.8-max',flavor:'openrouter'},
 anthropic:{label:'Claude',type:'anthropic',base:'https://api.anthropic.com',model:'claude-sonnet-5-5'},
 openai:{label:'OpenAI',type:'openai',base:'https://api.openai.com/v1',model:''},
 yandex:{label:'YandexGPT / Alice AI',type:'openai',base:'https://llm.api.cloud.yandex.net/v1',model:'gpt://{folder}/aliceai-llm',proxy:true},
 ollama:{label:'Ollama / Qwen3.8',type:'ollama',base:'http://localhost:11434',model:'qwen3.8:27b'},
 custom:{label:'Другой OpenAI-совместимый API',type:'openai',base:'',model:''}
};
function defaults(){return {primary:'qwen',secondary:'',system:'',proxy:'',sources:false,maxCards:24,maxChars:120000,timeout:600,idle:180,providers:Object.fromEntries(Object.entries(presets).map(([id,p])=>[id,{...p,key:'',folder:'',thinking:'high',maxTokens:32768,context:65536,temperature:''}]))};}
function endpoint(c,path){const base=new URL(c.base);if(!['https:','http:'].includes(base.protocol)||base.username||base.password||base.search||base.hash)throw Error('Нужен адрес API без пароля и параметров');if(base.protocol==='http:'&&!['localhost','127.0.0.1','[::1]'].includes(base.hostname))throw Error('Для внешнего API требуется HTTPS');return c.base.replace(/\/+$/,'').replace(/\/(chat\/completions|messages|api\/chat)$/,'')+path;}
function request(id,c,system,user){
 const type=c.type||'openai',model=(c.model||'').replace('{folder}',c.folder||'');
 if(!model||model.includes('{folder}'))throw Error('Укажите модель и ID каталога');
 let url,headers={'Content-Type':'application/json'},body;
 const messages=[{role:'system',content:system},{role:'user',content:user}];
 if(type==='anthropic'){
 url=endpoint(c,'/v1/messages').replace(/\/v1\/v1\//,'/v1/');
 Object.assign(headers,{'x-api-key':c.key,'anthropic-version':'2023-06-01','anthropic-dangerous-direct-browser-access':'true'});
 body={model,system,messages:[{role:'user',content:user}],max_tokens:+c.maxTokens||32768,stream:true};
 }else if(type==='ollama'){
 url=endpoint(c,'/api/chat');body={model,messages,stream:true,think:c.thinking!=='off',options:{num_ctx:+c.context||65536,num_predict:+c.maxTokens||32768}};
 }else{
 url=endpoint(c,'/chat/completions');body={model,messages,stream:true,max_tokens:+c.maxTokens||32768};
 if(id==='yandex'){headers.Authorization='Api-Key '+c.key;if(c.folder)headers['OpenAI-Project']=c.folder;}
 else if(c.key)headers.Authorization='Bearer '+c.key;
 if(c.flavor==='dashscope'){body.enable_thinking=c.thinking!=='off';if(body.enable_thinking)body.thinking_budget=c.thinking==='high'?16384:4096;body.stream_options={include_usage:true};}
 if(c.flavor==='openrouter')body.reasoning={effort:c.thinking==='off'?'none':c.thinking};
 }
 if(c.temperature!==''&&c.temperature!=null){if(type==='ollama')body.options.temperature=+c.temperature;else body.temperature=+c.temperature;}
 return {url,headers,body,type};
}
async function call(config,id,system,user,{signal,onProgress,fetchImpl=fetch,direct=false}={}){
 const c=config.providers[id];if(!c)throw Error('Подключение не настроено');
 const q=request(id,c,system,user),ctl=new AbortController();
 const abort=()=>ctl.abort();signal?.addEventListener('abort',abort,{once:true});if(signal?.aborted)ctl.abort();
 const timer=setTimeout(()=>ctl.abort(),Math.max(30,Math.min(1800,+config.timeout||600))*1000);
 let idle,answer='',reason=0,usage={},truncated=false;
 const arm=()=>{clearTimeout(idle);idle=setTimeout(()=>ctl.abort(),Math.max(15,Math.min(600,+config.idle||180))*1000);};
 function consume(d){
 if(d.error)throw Error('Ошибка API в потоке');
 let text='';
 if(q.type==='ollama'){text=d.message?.content||'';reason+=(d.message?.thinking||'').length;usage={input_tokens:d.prompt_eval_count||usage.input_tokens,output_tokens:d.eval_count||usage.output_tokens};truncated=d.done_reason==='length';}
 else if(q.type==='anthropic'){text=d.delta?.type==='text_delta'?d.delta.text:'';reason+=(d.delta?.thinking||'').length;Object.assign(usage,d.message?.usage||{},d.usage||{});truncated=truncated||d.delta?.stop_reason==='max_tokens';}
 else{const choice=d.choices?.[0]||{},delta=choice.delta||choice.message||{};text=typeof delta.content==='string'?delta.content:'';reason+=(delta.reasoning_content||delta.reasoning||'').length;Object.assign(usage,d.usage||{});truncated=truncated||choice.finish_reason==='length';}
 answer+=text;if(answer.length>500000)throw Error('Ответ превышает лимит размера');onProgress?.(answer,reason);
 }
 try{
 let url=q.url;
 if(c.proxy&&!direct){if(!config.proxy)throw Error('Укажите CORS-прокси');url=config.proxy.replace(/\/$/,'')+'/?url='+encodeURIComponent(url);}
 arm();
 const r=await fetchImpl(url,{method:'POST',headers:q.headers,body:JSON.stringify(q.body),signal:ctl.signal});
 if(!r.ok)throw Error('API HTTP '+r.status+(r.status===401?' — проверьте ключ':r.status===429?' — лимит запросов':r.status===404?' — проверьте адрес и модель':''));
 if((r.headers.get('content-type')||'').includes('application/json')){
 const d=await r.json();if(q.type==='anthropic'){answer=(d.content||[]).filter(x=>x.type==='text').map(x=>x.text).join('\n');usage=d.usage||{};truncated=d.stop_reason==='max_tokens';}else consume(d);
 }else{
 const reader=r.body.getReader(),decoder=new TextDecoder();let buffer='';
 const line=s=>{s=s.trim();if(!s||s.startsWith(':'))return;if(q.type!=='ollama'){if(!s.startsWith('data:'))return;s=s.slice(5).trim();}if(s==='[DONE]')return;let d;try{d=JSON.parse(s);}catch{throw Error('Некорректный поток API');}consume(d);};
 try{for(;;){const {value,done}=await reader.read();if(done)break;arm();buffer+=decoder.decode(value,{stream:true});if(buffer.length>2000000)throw Error('Некорректный поток API');const lines=buffer.split('\n');buffer=lines.pop();for(const s of lines)line(s);}buffer+=decoder.decode();line(buffer);}finally{await reader.cancel().catch(()=>{});}
 }
 if(!answer.trim())throw Error('API не вернул текст ответа; увеличьте лимит ответа или измените режим рассуждения');
 return {text:answer.trim(),truncated,usage:{input_tokens:usage.input_tokens||usage.prompt_tokens||0,output_tokens:usage.output_tokens||usage.completion_tokens||0}};
 }catch(e){if(ctl.signal.aborted)throw Error('Запрос отменён или превышено время ожидания');if(e instanceof TypeError)throw Error('API недоступен: проверьте сеть и CORS-прокси');throw e;}
 finally{clearTimeout(timer);clearTimeout(idle);signal?.removeEventListener('abort',abort);}
}
const api={presets,defaults,request,call};if(typeof module!=='undefined'&&module.exports)module.exports=api;else root.CMWorkAI=api;
})(typeof globalThis!=='undefined'?globalThis:this);
