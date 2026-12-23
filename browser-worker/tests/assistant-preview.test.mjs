import test from 'node:test';
import assert from 'node:assert/strict';
import { Readable } from 'node:stream';
import { AssistantPreviewAccounts,PREVIEW_PAGES,previewRequestPolicy,classifyPreviewAPI,sanitizePreviewBody,validPreviewPost,inspectPreviewPage,assistantCoverage,trustedAssistantBusiness } from '../assistant-preview.mjs';
import { createServer } from '../server.mjs';
import { serial } from '../browser.mjs';
import { OFFICIAL_ORIGIN,WorkerError } from '../core.mjs';

test('assistant closes its prior shopping context and restores a fresh service-worker-blocked one',async t=>{
  const f=fixture();t.after(()=>f.manager.close());
  const account=await f.manager.account('synthetic');
  await f.manager.restoreContext(account);
  const prior=account.context;
  assert.equal(prior.options.serviceWorkers,undefined);
  await f.manager.assistantSync('synthetic',2);
  assert.equal(prior.closed,true);
  assert.equal(f.contexts.length,2);
  assert.equal(f.contexts[1].options.serviceWorkers,'block');
  assert.equal(f.calls.save,0);assert.equal(f.calls.storage,0);
});

test('assistant refuses a new read if its prior context cannot be closed',async t=>{
  const f=fixture({closeFail:true});t.after(()=>f.manager.close());
  const account=await f.manager.account('synthetic');
  await f.manager.restoreContext(account);
  const prior=account.context;
  await assert.rejects(()=>f.manager.assistantSync('synthetic',2),e=>e.kind==='unavailable');
  assert.equal(prior.closed,false);
  assert.equal(f.manager.lifecycle.failedClosures.has(prior),true);
  assert.equal(f.contexts.length,1);assert.equal(f.calls.goto.length,0);
  assert.equal(f.calls.save,0);assert.equal(f.calls.storage,0);
});

// Only synthetic Playwright/profiles and in-process HTTP envelopes. No socket,
// browser installation, real platform request, local credentials or phone.
const secret='a'.repeat(64),BASE=OFFICIAL_ORIGIN+'/proxy/api/api/';
const path={phones:'apoc/express/detail',tabs:'express_trackbox/list/tab',list:'express_trackbox/list',pickup:'express_trackbox/list/cabinet/package'};
const params={phones:{box_popup_service:'express_assistant',entry_source:8},tabs:{contain_mail_order:true},list:{offset:0,count:10,query_type:0,status_type:0},pickup:{entry_source:0}};
const payload={phones:{new_binding_list:[{alias:'合成家人',mask_mobile:'199****0001',mobile:'19900000001',token:'SYNTHETIC_PRIVATE'}]},tabs:{result:{status_tab_list:[],mail_tab_list:[]}},list:{result:{track_info_list:[{order_sn:'SYNTHETIC_ORDER',tracking_number:'SYNTHETIC_TRACK',shipping_name:'合成快递',pick_code:'A-100',cookie:'SYNTHETIC_PRIVATE',address:'SYNTHETIC_PRIVATE'}]}},pickup:{result:{count:1,combine_list:[{order_sn:'SYNTHETIC_ORDER',pick_code:'A-100',headers:{Authorization:'SYNTHETIC_PRIVATE'}}]}}};
function profile(id='synthetic',version=2){return {account_id:id,generation:version,metadata:{viewport:{width:390,height:844},locale:'zh-CN',timezoneId:'Asia/Shanghai',userAgent:'SYNTHETIC_SAVED_UA'},storage_state:{cookies:[{name:'SYNTHETIC_COOKIE',value:'SYNTHETIC_PRIVATE',domain:'.yangkeduo.com',path:'/'}],origins:[]},session_storage:[{origin:OFFICIAL_ORIGIN,values:{SYNTHETIC_SESSION:'SYNTHETIC_PRIVATE'}}]};}
test('verified pickup renews only the same account encrypted profile and does not expose state',async t=>{
  const f=trustedFixture();t.after(()=>f.manager.close());
  let commits=0;
  f.manager.profiles.saveGuarded=async(id,saved,guard)=>{assert.equal(guard(),true);commits++;f.records.set(id,structuredClone(saved));};
  const result=await f.manager.assistantSync('synthetic',2);
  assert.equal(result.scoped_coverage.pickup.complete,true);assert.equal(commits,1);
  assert.equal(result.session_refresh.status,'saved');assert.equal(f.records.get('synthetic').generation,2);
  assert(!JSON.stringify(result).includes('SYNTHETIC_PRIVATE'));assert(f.contexts.every(c=>c.closed));
});
test('preview never commits renewal even if guarded persistence exists',async t=>{
  const f=fixture();t.after(()=>f.manager.close());let commits=0;
  f.manager.profiles.saveGuarded=async()=>{commits++;};
  await f.manager.assistantPreview('synthetic',2);assert.equal(commits,0);assert.equal(f.calls.storage,0);
});
function fixture({saved=true,onGoto,closeFail=false}={}){
  const contexts=[],records=new Map(saved?[['synthetic',profile()]]:[]),calls={load:0,save:0,cookies:0,storage:0,fetch:[],abort:[],goto:[]};
  const profiles={async load(id){calls.load++;return records.has(id)?structuredClone(records.get(id)):null;},async save(){calls.save++;throw new Error('SYNTHETIC_SAVE_FORBIDDEN');}};
  const browser={closed:false,isConnected(){return !this.closed;},contexts(){return contexts.filter(c=>!c.closed);},async close(){this.closed=true;for(const c of contexts)c.crash();},async newContext(options){
    const events=new Map(),context={options,closed:false,blockers:{},ws:null,routeHandler:null,
      on(event,listener){if(!events.has(event))events.set(event,new Set());events.get(event).add(listener);},off(event,listener){events.get(event)?.delete(listener);},emit(event,value){for(const listener of events.get(event)||[])listener(value);},
      async addInitScript(fn,arg){this.restore={fn,arg};},async newPage(){return page;},pages(){return [page];},async route(pattern,handler){assert.equal(pattern,'**/*');this.routeHandler=handler;},async routeWebSocket(pattern,handler){this.ws=handler;},
      async cookies(){calls.cookies++;throw new Error('SYNTHETIC_COOKIE_READ_FORBIDDEN');},async storageState(){calls.storage++;throw new Error('SYNTHETIC_SAVE_FORBIDDEN');},
      async close(){if(closeFail)throw new Error('SYNTHETIC_CLOSE_FAILURE');this.crash();},crash(){this.closed=true;this.emit('close');},
      async fire(url,method='POST',type='xhr',post={},data={},status=200,extra={}){
        const request={url:()=>url,method:()=>method,resourceType:()=>type,postDataJSON:()=>structuredClone(post),redirectedFrom:()=>null,frame:()=>({page:()=>page}),...extra};
        const upstream={status:()=>status,body:async()=>Buffer.isBuffer(data)?data:Buffer.from(JSON.stringify(data))};let outcome='none';
        const route={async fetch(options){assert.equal(options.maxRedirects,0);calls.fetch.push({url,method});return upstream;},async fulfill(){outcome='fulfilled';const response={url:()=>url,status:()=>status,request:()=>request,body:async()=>Buffer.isBuffer(data)?data:Buffer.from(JSON.stringify(data))};context.emit('response',response);},async abort(){outcome='aborted';calls.abort.push({url,method});},async continue(){throw new Error('SYNTHETIC_CONTINUE_FORBIDDEN');}};
        await context.routeHandler(route,request);return outcome;
      }};
    const page={current:'about:blank',url(){return this.current;},isClosed:()=>context.closed,setDefaultTimeout(){},setDefaultNavigationTimeout(){},
      async goto(url){calls.goto.push(url);this.current=url;assert.equal(await context.fire(url,'GET','document'),'fulfilled');if(onGoto)await onGoto(context,url);else if(url===PREVIEW_PAGES[0]){for(const kind of ['phones','tabs','list'])await context.fire(BASE+path[kind],'POST','xhr',params[kind],payload[kind]);}else await context.fire(BASE+path.pickup,'POST','xhr',params.pickup,payload.pickup);},
      async evaluate(fn,arg){if(fn.toString().includes('PREVIEW_SSR_BUSINESS_V4'))return structuredClone(context.ssr||{meta:{page:arg?.isPickup?'pickup':'search',status:'absent',store_path:'absent'},payloads:[]});if(fn.toString().includes('window.rawData'))return structuredClone(context.initialShape||{});return {...context.blockers};}};
    context.page=page;contexts.push(context);return context;
  }};
  const manager=new AssistantPreviewAccounts(profiles,{launch:async()=>browser,previewWait:0,previewBudget:2000});return {manager,calls,contexts,records,browser};
}
async function invoke(server,url,{method='POST',value={generation:2},headers={},raw}={}){
  const req=Readable.from([Buffer.from(raw??JSON.stringify(value))]);Object.assign(req,{url,method,headers:{'content-type':'application/json','x-parcel-browser-key':secret,...headers}});
  const res={headersSent:false,writeHead(status,headers){this.status=status;this.headers=headers;this.headersSent=true;},end(bytes){this.bytes=bytes||Buffer.alloc(0);}};await server.listeners('request')[0](req,res);return res;
}

test('RPC requires original private key and rejects any Origin before manager work',async()=>{
  const calls=[],server=createServer({assistantSync:async(...args)=>{calls.push(args);return {preview:true};}},secret);
  for(const headers of [{'x-parcel-browser-key':''},{'x-parcel-browser-key':'bad'},{origin:'https://example.invalid'},{origin:'null'},{origin:''}])assert.equal((await invoke(server,'/v1/accounts/synthetic/assistant-sync',{headers})).status,401);
  assert.deepEqual(calls,[]);const result=await invoke(server,'/v1/accounts/synthetic/assistant-sync');assert.equal(result.status,200);assert.equal(result.headers['cache-control'],'no-store');assert.deepEqual(calls,[['synthetic',2]]);
});
test('assistant RPC accepts only generation, rejects query paths and wrong method',async()=>{
  let calls=0;const server=createServer({assistantSync:async()=>{calls++;return {};}},secret);
  for(const value of [{},{generation:true},{generation:-1},{generation:'2'},{generation:2,url:PREVIEW_PAGES[0]},{generation:2,cookie:'SYNTHETIC_PRIVATE'}])assert.equal((await invoke(server,'/v1/accounts/synthetic/assistant-sync',{value})).status,400);
  for(const url of ['/v1/accounts/synthetic/assistant-sync?generation=2','/v1/accounts/a%2Fb/assistant-sync'])assert.ok((await invoke(server,url)).status>=400);
  assert.equal((await invoke(server,'/v1/accounts/synthetic/assistant-sync',{method:'GET'})).status,404);assert.equal(calls,0);
});
test('RPC errors never return raw browser exceptions',async()=>{
  const server=createServer({assistantSync:async()=>{throw new Error('SYNTHETIC_PRIVATE');}},secret),response=await invoke(server,'/v1/accounts/synthetic/assistant-sync');assert.equal(response.status,502);assert.equal(response.bytes.toString().includes('SYNTHETIC_PRIVATE'),false);
});
test('only exact four API POST paths and no user-info guess are classified',()=>{
  for(const kind of Object.keys(path))assert.equal(classifyPreviewAPI(BASE+path[kind],'POST')?.kind,kind);
  for(const url of [BASE+'express_trackbox/list/package/pickup',BASE+'lobit/binding/new/express/mobile',BASE+'express_trackbox/list/remove',BASE+'morder/user_mail_remove',BASE+'chat/send',BASE+'userinfo',BASE+'apoc/express/detail/find/bind',BASE+'express_trackbox/list?x=1','http://mobile.yangkeduo.com/api/express_trackbox/list','https://mobile.yangkeduo.com:4433/api/express_trackbox/list','https://user:pw@mobile.yangkeduo.com/api/express_trackbox/list',BASE+'express_trackbox%2flist',BASE+'express_trackbox/./list']){
    assert.equal(classifyPreviewAPI(url,'POST'),null);assert.equal(previewRequestPolicy(url,'GET','xhr').allow,false);
  }
  assert.equal(classifyPreviewAPI(BASE+path.list,'GET'),null);
});
test('official assets do not turn arbitrary GET, other documents or POST into allowed requests',()=>{
  assert.equal(previewRequestPolicy(PREVIEW_PAGES[0],'GET','document').allow,true);
  assert.equal(previewRequestPolicy('https://static.pddpic.com/assets/js/example.js','GET','script').allow,true);
  for(const [url,method,type] of [['https://mobile.yangkeduo.com/api/delete','GET','script'],['https://static.pddpic.com/assets/js/example.js','POST','script'],['https://static.pddpic.com/not-an-asset','GET','image'],['https://static.pddpic.com/assets/js/example.js','GET','document'],[PREVIEW_PAGES[0]+'&extra=1','GET','document'],['https://evil.example/assets/js/example.js','GET','script']])assert.equal(previewRequestPolicy(url,method,type).allow,false);
});
test('POST schemas reject arbitrary new fields, write-like operation flags and wrong list types',()=>{
  for(const kind of Object.keys(params))assert.equal(validPreviewPost(kind,params[kind]),true);
  for(const kind of Object.keys(params))assert.equal(validPreviewPost(kind,{...params[kind],operation:'pickup'}),false);
  for(const bad of [{...params.list,query_type:2},{...params.list,count:10000},{...params.list,offset:-1},{...params.list,mail_order_status:'ALL'},{...params.list,anti_content:{}},null,[]])assert.equal(validPreviewPost('list',bad),false);
});
test('sanitizer reconstructs fields and drops credentials, full phones, addresses, URLs and nested unknowns',()=>{
  const safe={phones:sanitizePreviewBody('phones',payload.phones),list:sanitizePreviewBody('list',payload.list),pickup:sanitizePreviewBody('pickup',payload.pickup)};
  const encoded=JSON.stringify(safe);assert.equal(encoded.includes('SYNTHETIC_PRIVATE'),false);assert.equal(encoded.includes('19900000001'),false);assert.equal(encoded.includes('cookie'),false);assert.equal(encoded.includes('headers'),false);assert.equal(encoded.includes('address'),false);
  assert.equal(safe.phones.new_binding_list[0].phone_masked,'199****0001');assert.equal(safe.list.track_info_list[0].pick_code,'A-100');
  const value=sanitizePreviewBody('list',{result:{track_info_list:[{tracking_number:'SYNTHETIC_TRACK',pick_code:'AccessToken=SYNTHETIC_PRIVATE',shipping_name:'https://evil.example',order_sn:{token:'SYNTHETIC_PRIVATE'},unknown:{token:'SYNTHETIC_PRIVATE'}}]}});assert.deepEqual(value,{track_info_list:[{tracking_number:'SYNTHETIC_TRACK'}]});
});
test('missing business schema and overlarge/recursive arrays are never successful empty lists',()=>{
  for(const [kind,body] of [['phones',{}],['phones',{new_binding_list:{}}],['tabs',{result:{status_tab_list:[]}}],['list',{result:{}}],['pickup',{result:{count:0}}],['pickup',{result:{count:-1,combine_list:[]}}],['other',{}],['phones',{new_binding_list:Array(301).fill({})}],['list',{result:{track_info_list:[{combine_list:[{combine_list:[{}]}]}]}}]])assert.throws(()=>sanitizePreviewBody(kind,body),e=>e instanceof WorkerError);
});
test('preview restores saved metadata, uses original queue, closes shared context, and never saves/reads credentials',async t=>{
  const f=fixture();t.after(()=>f.manager.close());const original=structuredClone(f.records.get('synthetic')),result=await f.manager.assistantPreview('synthetic',2);
  assert.equal(result.preview,true);assert.equal(result.complete,false);assert.equal(result.coverage,'unverified');assert.equal(result.identity,'unverified');assert.equal(result.entries.length,4);
  assert.deepEqual(f.calls.goto,PREVIEW_PAGES);assert.equal(f.contexts[0].options.userAgent,'SYNTHETIC_SAVED_UA');assert.equal(f.contexts[0].options.serviceWorkers,'block');assert.equal(f.contexts[0].restore.arg.entries[0].origin,OFFICIAL_ORIGIN);
  assert.equal(f.contexts[0].closed,true);assert.equal(f.manager.resources().live_contexts,0);assert.equal(f.calls.save+f.calls.cookies+f.calls.storage,0);assert.deepEqual(f.records.get('synthetic'),original);assert.equal(JSON.stringify(result).includes('SYNTHETIC_PRIVATE'),false);
});
test('missing authorization, stale generation and active login do not create a context',async t=>{
  const f=fixture({saved:false});t.after(()=>f.manager.close());await assert.rejects(()=>f.manager.assistantPreview('synthetic',0),e=>e.kind==='auth_expired');assert.equal(f.contexts.length,0);
  const g=fixture();t.after(()=>g.manager.close());await assert.rejects(()=>g.manager.assistantPreview('synthetic',1),e=>e.kind==='stale_generation');g.manager.activeLogin.set('synthetic','SYNTHETIC_CHALLENGE');await assert.rejects(()=>g.manager.assistantPreview('synthetic',2),e=>e.kind==='busy');assert.equal(g.contexts.length,0);
});
test('unknown requests, actual pickup submission, binding, WebSocket and popup cannot escape the guard',async t=>{
  let popupClosed=false,wsClosed=false;
  const f=fixture({onGoto:async(context,url)=>{
    if(url!==PREVIEW_PAGES[0])return context.fire(BASE+path.pickup,'POST','xhr',params.pickup,payload.pickup);
    for(const endpoint of ['express_trackbox/list/package/pickup','lobit/binding/new/express/mobile','chat/send','morder/user_mail_remove'])assert.equal(await context.fire(BASE+endpoint,'POST','xhr',{}),'aborted');
    context.ws({close(){wsClosed=true;}});context.emit('page',{async close(){popupClosed=true;}});
    assert.equal(await context.fire(PREVIEW_PAGES[0],'GET','document',{}, {},200,{frame:()=>({page:()=>({})})}),'aborted');
    for(const kind of ['phones','list'])await context.fire(BASE+path[kind],'POST','xhr',params[kind],payload[kind]);
  }});t.after(()=>f.manager.close());await f.manager.assistantPreview('synthetic',2);assert.equal(popupClosed&&wsClosed,true);assert.equal(f.calls.abort.length,5);assert(f.calls.fetch.every(item=>!item.url.endsWith('package/pickup')));
});
test('redirects are fetched once with maxRedirects=0 and blocked before fulfill or an unknown destination',async t=>{
  const f=fixture({onGoto:async(context)=>{await context.fire(BASE+path.phones,'POST','xhr',params.phones,{},302);}});t.after(()=>f.manager.close());await assert.rejects(()=>f.manager.assistantPreview('synthetic',2),e=>e.kind==='verification_required');assert.equal(f.contexts[0].closed,true);assert.equal(f.calls.fetch.length,2);assert.equal(f.calls.abort.length,1);
});
test('login/verification/terms visible blockers and rejected login navigation retain their specific kinds',async t=>{
  for(const [blocker,kind] of [['login','auth_expired'],['verification','verification_required'],['terms','terms_required']]){
    const f=fixture({onGoto:async context=>{context.blockers[blocker]=true;}});t.after(()=>f.manager.close());await assert.rejects(()=>f.manager.assistantPreview('synthetic',2),e=>e.kind===kind);assert.equal(f.contexts[0].closed,true);assert.equal(f.calls.save,0);
  }
  const f=fixture({onGoto:async context=>{await context.fire(OFFICIAL_ORIGIN+'/login.html','GET','document');}});t.after(()=>f.manager.close());await assert.rejects(()=>f.manager.assistantPreview('synthetic',2),e=>e.kind==='auth_expired');assert.equal(f.calls.fetch.length,1);
});
test('non-JSON, missing fields, denied requests and late verification do not become empty success',async t=>{
  for(const [data,status,expected] of [[Buffer.from('<html>login</html>'),200,'schema'],[{},200,'schema'],[{error_code:54001},200,'verification_required'],[{error_code:43058},200,'auth_expired'],[Buffer.from('<html>login</html>'),401,'auth_expired']]){
    const f=fixture({onGoto:async context=>{await context.fire(BASE+path.phones,'POST','xhr',params.phones,data,status);}});t.after(()=>f.manager.close());await assert.rejects(()=>f.manager.assistantPreview('synthetic',2),e=>e.kind===expected);assert.equal(f.contexts[0].closed,true);assert.equal(f.calls.save,0);
  }
  const f=fixture({onGoto:async(context,url)=>{if(url===PREVIEW_PAGES[0])for(const kind of ['phones','list'])await context.fire(BASE+path[kind],'POST','xhr',params[kind],payload[kind]);else await context.fire(BASE+path.pickup,'POST','xhr',params.pickup,{error_code:54001});}});t.after(()=>f.manager.close());await assert.rejects(()=>f.manager.assistantPreview('synthetic',2),e=>e.kind==='verification_required');
});
test('allowed endpoint with unexpected POST schema is aborted before any upstream call',async t=>{
  const f=fixture({onGoto:async context=>{await context.fire(BASE+path.list,'POST','xhr',{...params.list,action:'pickup'},payload.list);}});t.after(()=>f.manager.close());await assert.rejects(()=>f.manager.assistantPreview('synthetic',2),e=>e.kind==='schema');assert.equal(f.calls.fetch.length,1);
});
test('insufficient response evidence is incomplete even when pages load and arrays would otherwise be empty',async t=>{
  const f=fixture({onGoto:async()=>{}});t.after(()=>f.manager.close());await assert.rejects(()=>f.manager.assistantPreview('synthetic',2),e=>e.kind==='incomplete');assert.equal(f.contexts[0].closed,true);
});
test('same-account previews serialize and each restore is released without generation change',async t=>{
  let entered;const entry=new Promise(resolve=>{entered=resolve;});let release;const gate=new Promise(resolve=>{release=resolve;});let held=false;
  const f=fixture({onGoto:async(context,url)=>{if(!held){held=true;entered();await gate;}const kinds=url===PREVIEW_PAGES[0]?['phones','list']:['pickup'];for(const kind of kinds)await context.fire(BASE+path[kind],'POST','xhr',params[kind],payload[kind]);}});t.after(()=>f.manager.close());
  const first=f.manager.assistantPreview('synthetic',2);await entry;const second=f.manager.assistantPreview('synthetic',2);await Promise.resolve();assert.equal(f.contexts.length,1);release();await Promise.all([first,second]);assert.equal(f.contexts.length,2);assert(f.contexts.every(c=>c.closed));assert.equal(f.calls.load,5);assert.equal(f.calls.save,0);assert.equal(f.records.get('synthetic').generation,2);
});
test('independent candidate re-reads saved generation and same-generation session refreshes each time',async t=>{
  const f=fixture();t.after(()=>f.manager.close());await f.manager.assistantPreview('synthetic',2);
  const updated=profile('synthetic',3);updated.metadata.userAgent='SYNTHETIC_REFRESHED_UA';f.records.set('synthetic',updated);
  await assert.rejects(()=>f.manager.assistantPreview('synthetic',2),e=>e.kind==='stale_generation');assert.equal(f.contexts.length,1);
  await f.manager.assistantPreview('synthetic',3);assert.equal(f.contexts[1].options.userAgent,'SYNTHETIC_REFRESHED_UA');
  updated.metadata.userAgent='SYNTHETIC_SAME_GENERATION_REFRESH';await f.manager.assistantPreview('synthetic',3);assert.equal(f.contexts[2].options.userAgent,'SYNTHETIC_SAME_GENERATION_REFRESH');assert.equal(f.calls.save,0);
});
test('external generation changes during an in-flight preview reject output and still release context',async t=>{
  const f=fixture({onGoto:async(context,url)=>{for(const kind of url===PREVIEW_PAGES[0]?['phones','list']:['pickup'])await context.fire(BASE+path[kind],'POST','xhr',params[kind],payload[kind]);if(url===PREVIEW_PAGES[1])f.records.set('synthetic',profile('synthetic',3));}});t.after(()=>f.manager.close());
  await assert.rejects(()=>f.manager.assistantPreview('synthetic',2),e=>e.kind==='stale_generation');assert.equal(f.contexts[0].closed,true);assert.equal(f.calls.save,0);
});
test('failed context close remains counted by original shared lifecycle and cannot exceed capacity',async t=>{
  const f=fixture({closeFail:true});t.after(()=>f.manager.close());await f.manager.assistantPreview('synthetic',2);assert.equal(f.manager.resources().live_contexts,1);assert.equal(f.manager.lifecycle.failedClosures.size,1);assert.equal((await f.manager.account('synthetic')).context,null);
});
test('DOM inspection recognizes custom agreement controls and agree-continue buttons but ignores footer links',async()=>{
  const oldDoc=globalThis.document,oldStyle=globalThis.getComputedStyle;
  try{
    globalThis.getComputedStyle=()=>({display:'block',visibility:'visible'});
    for(const mode of ['custom','button','footer']){
      const dialog={innerText:'请同意查快递服务条款',getBoundingClientRect:()=>({width:100,height:100}),querySelector:()=>mode==='custom'?{}:null,querySelectorAll:()=>mode==='button'?[{innerText:'同意并继续'}]:[]};
      globalThis.document={querySelectorAll:selector=>selector==='input'?[]:mode==='footer'?[]:[dialog]};
      const page={async evaluate(fn){return fn();}};
      if(mode==='footer')await inspectPreviewPage(page);else await assert.rejects(()=>inspectPreviewPage(page),e=>e.kind==='terms_required');
    }
  }finally{globalThis.document=oldDoc;globalThis.getComputedStyle=oldStyle;}
});
test('v2 controlled failure preserves earlier accepted counts and redacted blocked routes',async t=>{
  const f=fixture({onGoto:async(context,url)=>{
    if(url===PREVIEW_PAGES[0]){
      for(const kind of ['phones','list'])await context.fire(BASE+path[kind],'POST','xhr',params[kind],payload[kind]);
      await context.fire(BASE+'SYNTHETIC_PRIVATE_NAMESPACE/user_info/19900000001?token=SYNTHETIC_PRIVATE','GET','fetch');
    }else await context.fire(BASE+path.pickup,'POST','xhr',params.pickup,{error_code:54001});
  }});t.after(()=>f.manager.close());
  await assert.rejects(()=>f.manager.assistantPreview('synthetic',2),e=>{
    assert.equal(e.kind,'verification_required');const d=e.preview_diagnostic;assert.equal(d.captured_responses,2);assert.equal(d.binding_rows_max,1);assert.equal(d.receive_rows_observed,1);assert.equal(d.api_responses_seen.pickup,1);assert.equal(d.blocked_requests,1);assert.equal(d.phase,'pickup_done');
    const text=JSON.stringify(d);assert(!text.includes('SYNTHETIC_PRIVATE'));assert(!text.includes('19900000001'));assert(!text.includes('?token'));return true;
  });assert.equal(f.contexts[0].closed,true);assert.equal(f.calls.save,0);
});
test('v2 SSR shape can show rows without XHR and remains an incomplete, unauthenticated diagnostic',async t=>{
  const f=fixture({onGoto:async(context)=>{context.initialShape={raw_kind:'object',raw_top_keys:['store','SYNTHETIC_PRIVATE'],store_kind:'object',store_known_keys:['phoneList','expressListData','SYNTHETIC_PRIVATE'],phone_rows:15,list_rows:7,pickup_rows:2,main_present:true,main_child_count:2,document_ready:true};}});t.after(()=>f.manager.close());
  await assert.rejects(()=>f.manager.assistantPreview('synthetic',2),e=>{assert.equal(e.kind,'incomplete');const d=e.preview_diagnostic;assert.equal(d.captured_responses,0);assert.equal(d.phase,'evidence_check');assert.equal(d.initial_shapes.length,2);assert.equal(d.initial_shapes[0].phone_rows,15);assert.equal(d.initial_shapes[0].list_rows,7);assert(!JSON.stringify(d).includes('SYNTHETIC_PRIVATE'));return true;});
});
test('v2 retains a fixed diagnostic when context release itself unexpectedly throws',async t=>{
  const f=fixture();t.after(()=>f.manager.close());f.manager.releaseAccountContext=async()=>{throw new Error('SYNTHETIC_PRIVATE_CLOSE');};
  await assert.rejects(()=>f.manager.assistantPreview('synthetic',2),e=>{assert.equal(e.kind,'unavailable');assert.equal(e.preview_diagnostic.captured_responses,4);assert(!JSON.stringify(e.preview_diagnostic).includes('SYNTHETIC_PRIVATE'));return true;});
});
test('v3 zero-XHR SSR first screen normalizes phones and parcels without requiring optional pickup scope',async t=>{
  const phones={new_binding_list:Array(7).fill({mobile_id:'SYNTHETIC_ID',mask_mobile:'199****0001'})},list={result:{track_info_list:Array.from({length:10},(_,n)=>({tracking_number:'SYNTHETIC_TRACK_'+n,pick_code:'A-'+n}))}};
  const f=fixture({onGoto:async(context,url)=>{context.ssr=url===PREVIEW_PAGES[0]?{meta:{page:'search',store_path:'rawData.store',status:'available',phone_rows:7,parcel_rows:10,groups:[{scope:'receive',tab_key_kind:'numeric',page:1,row_count:10,has_more:true}]},payloads:[{kind:'phones',body:phones},{kind:'list',query_type:0,body:list}]}:{meta:{page:'pickup',store_path:'absent',status:'absent'},payloads:[]};}});t.after(()=>f.manager.close());
  const result=await f.manager.assistantPreview('synthetic',2);assert.equal(result.complete,false);assert.equal(result.entries.length,2);assert(result.entries.every(e=>e.source==='ssr'));assert.equal(result.diagnostic.api_responses_seen.list,0);assert.equal(result.ssr[0].phone_rows,7);assert.equal(result.ssr[0].groups[0].has_more,true);assert.equal(f.calls.save+f.calls.cookies+f.calls.storage,0);assert.equal(f.contexts[0].closed,true);
});
test('v3 controlled later failure retains sanitized private SSR partial without exposing unknown data',async t=>{
  const f=fixture({onGoto:async(context,url)=>{if(url===PREVIEW_PAGES[0])context.ssr={meta:{page:'search',status:'available',store_path:'rawData.store'},payloads:[{kind:'phones',body:payload.phones},{kind:'list',query_type:0,body:payload.list}]};else{context.ssr={meta:{page:'pickup',status:'absent',store_path:'absent'},payloads:[]};await context.fire(BASE+path.pickup,'POST','xhr',params.pickup,{error_code:54001});}}});t.after(()=>f.manager.close());
  await assert.rejects(()=>f.manager.assistantPreview('synthetic',2),e=>{assert.equal(e.kind,'verification_required');assert.equal(e.preview_partial.entries.length,2);assert.equal(e.preview_partial.complete,false);assert(!JSON.stringify(e.preview_partial).includes('SYNTHETIC_PRIVATE'));return true;});
});

function trustedFixture(options={}){
  const f=fixture({...options,onGoto:async(c,url)=>{
    c.storageState=async()=>{f.calls.storage++;return structuredClone(profile().storage_state);};
    if(url===PREVIEW_PAGES[0])c.ssr={meta:{page:'search',store_path:'rawData.store',status:'available',phone_rows:1,parcel_rows:1,groups:[{scope:'receive',page:1,row_count:1,has_more:true}]},payloads:[{kind:'phones',body:payload.phones},{kind:'list',query_type:0,body:payload.list}]};
    else c.ssr={meta:{page:'pickup',store_path:'rawData.stores.store',status:'available',phone_rows:1,parcel_rows:1,pickup_count_matches:true},payloads:[{kind:'pickup',body:payload.pickup}]};
    if(options.afterGoto)await options.afterGoto(c,url,f);
  }});
  if(!options.saveFail)f.manager.profiles.save=async(id,value)=>{f.calls.save++;f.records.set(id,structuredClone(value));};
  return f;
}
test('assistant-sync yields a stable sealed scoped bundle and never snapshots or writes the profile',async t=>{
  const f=trustedFixture();t.after(()=>f.manager.close());const before=structuredClone(f.records.get('synthetic')),result=await f.manager.assistantSync('synthetic',2);
  assert.equal(result.schema_version,1);assert.equal(result.capture_kind,'pdd_assistant');assert.equal(result.preview,false);assert.equal(result.complete,false);assert.equal(result.producer_complete,false);assert.equal(result.identity,'unverified');
  assert.equal(result.scoped_coverage.receive.complete,false);assert.equal(result.scoped_coverage.receive.reason,'first_screen_only');assert.equal(result.scoped_coverage.pickup.complete,true);
  assert.deepEqual(result.session_refresh,{status:'skipped',reason:'no_verified_pickup_or_guarded_store'});assert(!result.warnings.includes('session_refresh_disabled_for_safe_read'));
  assert.equal(f.calls.save+f.calls.storage+f.calls.cookies,0);assert.deepEqual(f.records.get('synthetic'),before);assert.equal(f.contexts[0].closed,true);
});
test('preview and network-only sync remain read-only; network-only pickup never claims full coverage',async t=>{
  const f=trustedFixture();t.after(()=>f.manager.close());await f.manager.assistantPreview('synthetic',2);assert.equal(f.calls.save+f.calls.storage+f.calls.cookies,0);
  const g=fixture();t.after(()=>g.manager.close());const result=await g.manager.assistantSync('synthetic',2);assert.equal(result.session_refresh.status,'skipped');assert.equal(g.calls.save+g.calls.storage,0);assert.equal(result.scoped_coverage.pickup.complete,false);
});
test('pickup complete requires explicit latest SSR count equality, stable IDs and validated schema',()=>{
  const entry={kind:'pickup',source:'ssr',page:'pickup',data:{count:2,combine_list:[{tracking_number:'SYNTHETIC_TRACK',pickup_status:2}]}};
  assert.equal(assistantCoverage([entry],[{page:'pickup',status:'available',pickup_count_matches:false}]).pickup.complete,false);
  const matching={...entry,data:{...entry.data,count:1}};assert.equal(assistantCoverage([matching],[{page:'pickup',status:'schema',pickup_count_matches:true}]).pickup.complete,false);
  const noIdentity={...entry,data:{count:1,combine_list:[{pick_code:'SYNTHETIC_ONLY_CODE'}]}};assert.equal(assistantCoverage([noIdentity],[{page:'pickup',status:'available',pickup_count_matches:true}]).pickup.complete,false);
  const duplicate={...entry,data:{count:2,combine_list:[{tracking_number:'SYNTHETIC_DUP'},{tracking_number:'SYNTHETIC_DUP'}]}};assert.equal(assistantCoverage([duplicate],[{page:'pickup',status:'available',pickup_count_matches:true}]).pickup.complete,false);
  const empty={...entry,data:{count:0,combine_list:[]}};assert.equal(assistantCoverage([empty],[{page:'pickup',status:'available',pickup_count_matches:true}]).pickup.complete,true);
  assert.equal(assistantCoverage([{...empty,source:'network'}],[{page:'pickup',status:'available',pickup_count_matches:true}]).pickup.complete,false);
  assert.equal(assistantCoverage([matching,{...entry,source:'network'}],[{page:'pickup',status:'available',pickup_count_matches:true}]).pickup.complete,false);
  const carrierOnly={...entry,data:{count:1,combine_list:[{shipping_id:123,pick_code:'SYNTHETIC_ONLY_CODE'}]}};assert.equal(assistantCoverage([carrierOnly],[{page:'pickup',status:'available',pickup_count_matches:true}]).pickup.complete,false);
  const changedInventory={...matching,source:'network',data:{count:1,combine_list:[{tracking_number:'SYNTHETIC_OTHER_TRACK'}]}};assert.equal(assistantCoverage([matching,changedInventory],[{page:'pickup',status:'available',pickup_count_matches:true}]).pickup.complete,false);
  const data=sanitizePreviewBody('list',{result:{track_info_list:[{tracking_number:'SYNTHETIC_TRACK',status_type:500,status_type_desc:'SYNTHETIC_NATIVE_TEXT'}]}});assert.equal(data.track_info_list[0].status_type,500);assert.equal(Object.hasOwn(data.track_info_list[0],'collected'),false);
  assert.equal(trustedAssistantBusiness([{kind:'phones',source:'ssr',page:'search',data:{new_binding_list:[]}}],[],new Set()),false);
});
test('a forbidden profile writer is never entered, including delayed-write and late-auth write hooks',async t=>{
  for(const mode of ['delayed_write','late_auth']){
    const f=trustedFixture();t.after(()=>f.manager.close());const before=structuredClone(f.records.get('synthetic'));let invoked=0;
    f.manager.profiles.save=async()=>{invoked++;if(mode==='delayed_write'){await new Promise(r=>setTimeout(r,60));f.records.set('synthetic',profile('synthetic',1));}else await f.contexts[0].fire(BASE+path.list,'POST','xhr',params.list,{error_code:43058});};
    const result=await f.manager.assistantSync('synthetic',2);assert.equal(result.session_refresh.status,'skipped');assert.equal(invoked,0);assert.equal(f.calls.storage,0);assert.deepEqual(f.records.get('synthetic'),before);assert.equal(f.contexts[0].closed,true);
    f.records.set('synthetic',profile('synthetic',3));await new Promise(r=>setTimeout(r,70));assert.equal(f.records.get('synthetic').generation,3);
  }
});
test('final generation fence checks disk, holder, page, context and active login without snapshotting storage',async t=>{
  for(const mode of ['disk','holder','page','context','login']){
    const f=trustedFixture();t.after(()=>f.manager.close());const load=f.manager.profiles.load;let count=0;
    f.manager.profiles.load=async id=>{const value=await load(id);if(++count===3){const a=await f.manager.account('synthetic');if(mode==='disk')value.generation=3;if(mode==='holder')f.manager.accounts.set('synthetic',{...a});if(mode==='page')a.page={};if(mode==='context')a.context={close:async()=>{throw new Error('replacement_must_not_close');}};if(mode==='login')f.manager.activeLogin.set('synthetic','SYNTHETIC_CHALLENGE');}return value;};
    await assert.rejects(()=>f.manager.assistantSync('synthetic',2),e=>e.kind==='stale_generation');assert.equal(f.calls.save+f.calls.storage,0);assert.equal(f.contexts[0].closed,true);
  }
});
test('late auth, verification and schema in an accepted route fail before sealing',async t=>{
  for(const [mode,expected] of [['auth','auth_expired'],['verification','verification_required'],['schema','schema']]){
    const f=trustedFixture({afterGoto:async(c,url)=>{if(url!==PREVIEW_PAGES[1])return;setTimeout(()=>{void c.fire(BASE+path.list,'POST','xhr',params.list,mode==='auth'?{error_code:43058}:mode==='verification'?{error_code:54001}:{result:{unknown:'SYNTHETIC_PRIVATE'}});},0);}});t.after(()=>f.manager.close());f.manager.previewWait=5;
    await assert.rejects(()=>f.manager.assistantSync('synthetic',2),e=>e.kind===expected);assert.equal(f.calls.save+f.calls.storage,0);assert.equal(f.contexts[0].closed,true);
  }
});
test('final sealed data and coverage agree when a late accepted pickup has a mismatched count',async t=>{
  const f=trustedFixture({afterGoto:async(c,url)=>{if(url===PREVIEW_PAGES[1])setTimeout(()=>{void c.fire(BASE+path.pickup,'POST','xhr',params.pickup,{result:{count:2,combine_list:[{tracking_number:'SYNTHETIC_LATE_TRACK'}]}});},0);}});t.after(()=>f.manager.close());f.manager.previewWait=5;
  const result=await f.manager.assistantSync('synthetic',2);assert.equal(result.scoped_coverage.pickup.complete,false);assert.deepEqual(result.scoped_coverage,assistantCoverage(result.entries,result.ssr));assert.equal(f.calls.save+f.calls.storage,0);assert.equal(f.contexts[0].closed,true);
});
test('new requests during final generation load are aborted and cannot mutate a sealed batch',async t=>{
  const f=trustedFixture();t.after(()=>f.manager.close());const load=f.manager.profiles.load;let count=0,outcome;
  f.manager.profiles.load=async id=>{const value=await load(id);if(++count===3)outcome=await f.contexts[0].fire(BASE+path.pickup,'POST','xhr',params.pickup,{error_code:43058});return value;};
  const result=await f.manager.assistantSync('synthetic',2);assert.equal(outcome,'aborted');assert.equal(result.scoped_coverage.pickup.complete,true);assert.deepEqual(result.scoped_coverage,assistantCoverage(result.entries,result.ssr));assert.equal(f.calls.save+f.calls.storage,0);
});
test('assistant sync and preview wait on the original account serial queue without nesting a second lock',async t=>{
  const f=trustedFixture();t.after(()=>f.manager.close());const account=await f.manager.account('synthetic');let release;const gate=new Promise(r=>release=r),old=serial(account,()=>gate);const next=f.manager.assistantSync('synthetic',2);await new Promise(r=>setTimeout(r,5));assert.equal(f.calls.goto.length,0);release();await old;await next;assert.equal(f.calls.save,0);
  const second=await f.manager.assistantPreview('synthetic',2);assert.equal(second.preview,true);assert.equal(f.calls.save,0);assert.equal(f.manager.resources().max_live_contexts,3);
});
test('sync failed context close is an explicit resource error and retains its original lifecycle lease',async t=>{
  const f=trustedFixture({closeFail:true});t.after(()=>f.manager.close());await assert.rejects(()=>f.manager.assistantSync('synthetic',2),e=>e.kind==='unavailable');assert.equal(f.manager.resources().live_contexts,1);assert.equal(f.manager.resources().max_live_contexts,3);assert.equal((await f.manager.account('synthetic')).context,null);
});
test('read timeout closes context and no delayed accepted route can start profile writes',async t=>{
  const f=trustedFixture({afterGoto:async(c,url)=>{if(url===PREVIEW_PAGES[1])c.ssr.meta.status='available';}});t.after(()=>f.manager.close());f.manager.previewWait=25;f.manager.previewBudget=35;
  await assert.rejects(()=>f.manager.assistantSync('synthetic',2),e=>e.kind==='incomplete');assert.equal(f.contexts[0].closed,true);await new Promise(r=>setTimeout(r,70));assert.equal(f.calls.save+f.calls.storage,0);
});

test('production full visible-body scan detects login/verification/terms prompts outside dialogs without returning page text',async()=>{
  const previous=globalThis.document;
  try{
    const page={evaluate:async(fn,arg)=>fn(arg)};
    for(const [text,kind] of [['请先登录','auth_expired'],['请完成验证','verification_required'],['请先同意服务协议','terms_required']]){
      globalThis.document={body:{innerText:text},querySelectorAll:()=>[]};await assert.rejects(()=>inspectPreviewPage(page,{fullBody:true}),e=>e.kind===kind&&!e.message.includes(text));
    }
    globalThis.document={body:{innerText:'查看服务条款'},querySelectorAll:()=>[]};await inspectPreviewPage(page,{fullBody:true});
  }finally{globalThis.document=previous;}
});

function paginationFixture({failure=null,noProgress=false}={}){
  let wheels=0;const first=[{tracking_number:'SYNTHETIC_PAGE_1'},{tracking_number:'SYNTHETIC_PAGE_2'}];
  const f=fixture({onGoto:async(c,url)=>{
    if(url===PREVIEW_PAGES[0]){
      c.ssr={meta:{page:'search',status:'available',store_path:'rawData.store',phone_rows:1,parcel_rows:2,groups:[{scope:'receive',page:1,row_count:2,has_more:true}]},payloads:[{kind:'phones',body:payload.phones},{kind:'list',query_type:0,offset:0,count:2,status_type:0,body:{result:{track_info_list:first}}}]};
      c.page.mouse={wheel:async(x,y)=>{assert.deepEqual([x,y],[0,1600]);wheels++;if(noProgress)return;await c.fire(BASE+path.list,'POST','xhr',{offset:2,count:2,query_type:0,status_type:0},failure||{result:{track_info_list:[{tracking_number:'SYNTHETIC_PAGE_3'}]}});}};
    }else c.ssr={meta:{page:'pickup',status:'available',store_path:'rawData.stores.store',phone_rows:0,parcel_rows:1,pickup_server_count:1,pickup_count_matches:true},payloads:[{kind:'pickup',body:{result:{count:1,combine_list:[{tracking_number:'SYNTHETIC_PICKUP',pick_code:'3-4-5'}]}}}]};
  }});f.manager.previewBudget=12000;return {...f,wheels:()=>wheels};
}
test('production native scroll returns more receive pages and preserves independent complete pickup',async t=>{
 const f=paginationFixture();t.after(()=>f.manager.close());const result=await f.manager.assistantSync('synthetic',2);
 assert.equal(f.wheels(),1);assert.equal(result.scoped_coverage.receive.complete,false);assert.equal(result.scoped_coverage.receive.reason,'bounded_pagination');
 assert.deepEqual(result.scoped_coverage.receive.pagination,{pages_observed:2,rows_unique:3,terminal:true,stop_reason:'terminal'});
 assert.equal(result.scoped_coverage.pickup.complete,true);assert.equal(f.calls.save,0);assert.equal(f.calls.storage,0);assert.equal(f.contexts[0].closed,true);
 assert.equal(f.calls.fetch.filter(x=>x.url===BASE+path.list).length,1);assert(!JSON.stringify(result).includes('SYNTHETIC_PRIVATE'));
});
test('ordinary pagination schema failure retains earlier valid receive plus independent pickup without empty success',async t=>{
 const f=paginationFixture({failure:{result:{unexpected:[]}}});t.after(()=>f.manager.close());const result=await f.manager.assistantSync('synthetic',2);
 assert.equal(f.wheels(),1);assert.equal(result.scoped_coverage.receive.rows_observed,2);assert.equal(result.scoped_coverage.receive.complete,false);assert.equal(result.scoped_coverage.receive.pagination.stop_reason,'query_failed');assert.equal(result.scoped_coverage.pickup.complete,true);assert.equal(f.calls.save,0);
});
test('pagination authentication and verification still stop immediately and cannot be disguised as partial success',async t=>{
 for(const code of [43058,54001]){const f=paginationFixture({failure:{error_code:code}});t.after(()=>f.manager.close());await assert.rejects(()=>f.manager.assistantSync('synthetic',2),e=>e.kind===(code===43058?'auth_expired':'verification_required'));assert.equal(f.wheels(),1);assert.equal(f.calls.goto.length,1);assert.equal(f.calls.save,0);assert.equal(f.contexts[0].closed,true);}
});
test('pagination no-progress stops after two normal scrolls and still seals current pickup',async t=>{
 const f=paginationFixture({noProgress:true});t.after(()=>f.manager.close());const result=await f.manager.assistantSync('synthetic',2);assert.equal(f.wheels(),2);assert.equal(result.scoped_coverage.receive.pagination.stop_reason,'no_progress');assert.equal(result.scoped_coverage.pickup.complete,true);
});
test('preview remains first screen and never scrolls a loaded receive list',async t=>{
 const f=paginationFixture();t.after(()=>f.manager.close());const result=await f.manager.assistantPreview('synthetic',2);assert.equal(f.wheels(),0);assert.equal(result.preview,true);assert.equal(result.scoped_coverage,undefined);
});

test('slow native receive response beyond the phase deadline closes its old context before PU and cannot alter sealed pickup',async t=>{
 let wheelCount=0;const pending=[];
 const f=fixture({onGoto:async(c,url)=>{
  if(url===PREVIEW_PAGES[0]){
   c.ssr={meta:{page:'search',status:'available',store_path:'rawData.store',phone_rows:1,parcel_rows:1,groups:[{scope:'receive',has_more:true}]},payloads:[{kind:'phones',body:payload.phones},{kind:'list',query_type:0,offset:0,count:1,status_type:0,body:payload.list}]};
   const original=c.routeHandler;
   c.page.mouse={wheel:async()=>{
    wheelCount++;c.routeHandler=(route,request)=>{const fetch=route.fetch.bind(route);route.fetch=async options=>{await new Promise(r=>setTimeout(r,2500));return fetch(options);};return original(route,request);};
    pending.push(c.fire(BASE+path.list,'POST','xhr',{offset:1,count:1,status_type:0,query_type:0},{result:{track_info_list:[{tracking_number:'SYNTHETIC_LATE_RECEIVE',pick_code:'SYNTHETIC_LATE_CODE'}]}}));
   }};
  }else c.ssr={meta:{page:'pickup',status:'available',store_path:'rawData.stores.store',phone_rows:0,parcel_rows:1,pickup_server_count:1,pickup_count_matches:true},payloads:[{kind:'pickup',body:{result:{count:1,combine_list:[{tracking_number:'SYNTHETIC_PICKUP_ONLY',pick_code:'3-4-5'}]}}}]};
 }});f.manager.previewBudget=8000;t.after(()=>f.manager.close());
 const result=await f.manager.assistantSync('synthetic',2),before=JSON.stringify(result);
 assert.equal(wheelCount,1);assert.equal(result.scoped_coverage.pickup.complete,true);assert.equal(result.scoped_coverage.receive.pagination.stop_reason,'query_failed');assert.equal(f.contexts.length,2);assert(f.contexts.every(c=>c.closed));
 await Promise.allSettled(pending);assert.equal(JSON.stringify(result),before);assert(!before.includes('SYNTHETIC_LATE_RECEIVE'));assert.equal(f.manager.resources().live_contexts,0);assert.equal(f.calls.save,0);
});

test('a timed-out pagination context that cannot close never permits a parallel replacement or false pickup success',async t=>{
 const pending=[];const f=fixture({closeFail:true,onGoto:async(c,url)=>{
  if(url!==PREVIEW_PAGES[0])throw new Error('PICKUP_MUST_NOT_OPEN_WITH_UNCLOSED_CONTEXT');
  c.ssr={meta:{page:'search',status:'available',groups:[{scope:'receive',has_more:true}]},payloads:[{kind:'phones',body:payload.phones},{kind:'list',query_type:0,offset:0,count:1,status_type:0,body:payload.list}]};
  const original=c.routeHandler;c.page.mouse={wheel:async()=>{c.routeHandler=(route,request)=>{const fetch=route.fetch.bind(route);route.fetch=async options=>{await new Promise(r=>setTimeout(r,2200));return fetch(options);};return original(route,request);};pending.push(c.fire(BASE+path.list,'POST','xhr',{offset:1,count:1,status_type:0,query_type:0},{result:{track_info_list:[]}}));}};
 }});f.manager.previewBudget=8000;t.after(()=>f.manager.close());await assert.rejects(()=>f.manager.assistantSync('synthetic',2),e=>e.kind==='unavailable');assert.equal(f.contexts.length,1);assert.equal(f.calls.goto.length,1);assert.equal(f.manager.resources().live_contexts,1);assert.equal(f.calls.save,0);await Promise.allSettled(pending);
});
