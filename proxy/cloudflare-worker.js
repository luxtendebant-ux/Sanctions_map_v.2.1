/* Deploy as a Cloudflare Worker. ALLOWED_ORIGIN must be the map origin.
   No logging of headers, credentials, query strings or response bodies. */
const HOSTS=new Set(['dashscope-intl.aliyuncs.com','dashscope-us.aliyuncs.com','dashscope.aliyuncs.com','openrouter.ai','api.anthropic.com','api.openai.com','llm.api.cloud.yandex.net','ofac.treasury.gov','home.treasury.gov','www.gov.uk','eur-lex.europa.eu','www.consilium.europa.eu','www.seco.admin.ch','www.international.gc.ca','publication.pravo.gov.ru','www.nalog.gov.ru','www.mofcom.gov.cn','www.justice.gov','www.bis.gov','www.ecfr.gov','www.irs.gov']);
const API=new Set(['dashscope-intl.aliyuncs.com','dashscope-us.aliyuncs.com','dashscope.aliyuncs.com','openrouter.ai','api.anthropic.com','api.openai.com','llm.api.cloud.yandex.net']);
export default {async fetch(request,env){
 const origin=env.ALLOWED_ORIGIN||'https://luxtendebant-ux.github.io';
 const headers={'Access-Control-Allow-Origin':origin,'Access-Control-Allow-Methods':'GET,POST,OPTIONS','Access-Control-Allow-Headers':'Content-Type,Authorization,x-api-key,anthropic-version,anthropic-dangerous-direct-browser-access,OpenAI-Project','Vary':'Origin','Cache-Control':'no-store'};
 const fail=(status)=>new Response('Proxy request rejected',{status,headers});
 if(request.headers.get('Origin')!==origin)return fail(403);
 if(request.method==='OPTIONS')return new Response(null,{status:204,headers});
 let url;try{url=new URL(new URL(request.url).searchParams.get('url'));}catch{return fail(400);}
 if(url.protocol!=='https:'||url.port||url.username||url.password||!HOSTS.has(url.hostname)||!['GET','POST'].includes(request.method))return fail(403);
 const isAPI=API.has(url.hostname);
 if(request.method==='POST'&&(!isAPI||!/(?:\/chat\/completions|\/messages)$/.test(url.pathname)))return fail(403);
 if(request.method==='GET'&&isAPI&&!/\/models$/.test(url.pathname))return fail(403);
 if(+(request.headers.get('Content-Length')||0)>1000000)return fail(413);
 const forward=new Headers();for(const key of ['Content-Type',...(isAPI?['Authorization','x-api-key','anthropic-version','anthropic-dangerous-direct-browser-access','OpenAI-Project']:[])])if(request.headers.has(key))forward.set(key,request.headers.get(key));
 try{const response=await fetch(url,{method:request.method,headers:forward,body:request.method==='POST'?request.body:null,redirect:'manual',signal:AbortSignal.timeout(600000)});
 if(response.status>=300&&response.status<400)return fail(502);
 return new Response(response.body,{status:response.status,headers:{...headers,'Content-Type':response.headers.get('Content-Type')||'text/plain'}});
 }catch{return fail(502);}
}};
