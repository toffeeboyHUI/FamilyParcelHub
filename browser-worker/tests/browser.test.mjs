import test from 'node:test';
import assert from 'node:assert/strict';
import { deflateSync } from 'node:zlib';
import { BrowserAccounts, detailPlan, captureDiagnostic, detailShipmentEvidence, transportTextEvidence } from '../browser.mjs';
import { WorkerError,OFFICIAL_ORIGIN } from '../core.mjs';

// Fake Playwright surface only. No real browser, HTTP, account or SMS is used.
function saved(id,version=2){return {account_id:id,generation:version,metadata:{viewport:{width:390,height:844},userAgent:'SYNTHETIC_STABLE_UA',locale:'zh-CN',timezoneId:'Asia/Shanghai'},storage_state:{cookies:[{name:'synthetic',value:id,domain:'.yangkeduo.com',path:'/'}],origins:[]},session_storage:[{origin:OFFICIAL_ORIGIN,values:{synthetic:'SYNTHETIC_SESSION'}}]};}
function setup(initial=[],options={}){
  const records=new Map(initial.map(record=>[record.account_id,structuredClone(record)])),writes=[],contexts=[];
  const profiles={async load(id){return records.has(id)?structuredClone(records.get(id)):null;},async save(id,record){writes.push(id);records.set(id,structuredClone(record));}};
  let onGoto=async()=>({orders:[]}),onWheel=async()=>{},launches=0,qr={entry:false,present:false,visible:true};
  const browser={version:()=> '146.0.0.0',async close(){},async newContext(metadata){
    const listeners=new Set(),context={metadata,closed:false,storageOptions:[],async addInitScript(fn,arg){this.init={fn,arg};},on(event,fn){if(event==='response')listeners.add(fn);},off(event,fn){if(event==='response')listeners.delete(fn);},
      async close(){this.closed=true;},pages(){return [page];},async cookies(){return structuredClone(this.cookieValues??metadata.storageState?.cookies??[]);},async storageState(options){this.storageOptions.push(options);return metadata.storageState||{cookies:[{name:'synthetic',value:'SYNTHETIC_NEW_SESSION',domain:'.yangkeduo.com',path:'/'}],origins:[]};},async newPage(){return page;},
      emit(body,status=200,options={}){const response={url:()=>OFFICIAL_ORIGIN+'/proxy/api/api/aristotle/order_list_v4',status:()=>status,request:()=>({method:()=> 'POST',postDataJSON:()=>options.postData||({type:'all',page:1,size:10,offset:''}),headers:()=>({})}),body:options.body||(async()=>Buffer.from(JSON.stringify(body)))};for(const listener of listeners)listener(response);}};
    const page={currentUrl:'about:blank',events:[],setDefaultTimeout(){},setDefaultNavigationTimeout(){},url(){return this.currentUrl;},async goto(url){this.currentUrl=url;context.documentData=null;const body=await onGoto(context,url);if(new URL(url).pathname==='/orders.html'&&body!==undefined)context.emit(body);},async screenshot(){return Buffer.from([137,80,78,71]);},async evaluate(fn){if(fn.toString().includes('const raw=window.rawData'))return structuredClone(context.documentData??null);return fn.toString().includes('sessionStorage')?{synthetic:'SYNTHETIC_SESSION'}:null;},
      locator(selector){if(selector==='.qr-code-login-container')return {async count(){return qr.present?1:0;},first(){return {async isVisible(){return qr.visible;},async evaluate(){return structuredClone(qr.snapshot);}};}};return {async evaluateAll(){return [];}};},
      getByText(text,options){return {first(){return {async count(){return text==='查看物流'&&context.showExpress||text instanceof RegExp&&text.test(context.splitLabel||'')?1:0;},async waitFor(){if(text!=='扫码登录'||!options?.exact||!qr.entry)throw new Error('Synthetic missing QR entry');},async click(){if(text==='查看物流'&&context.showExpress){page.events.push(['official-view-express']);return page.goto(OFFICIAL_ORIGIN+'/goods_express.html?order_sn='+new URL(page.url()).searchParams.get('order_sn'));}if(text instanceof RegExp&&text.test(context.splitLabel||'')){page.events.push(['official-split']);if(context.splitClickError)throw context.splitClickError;return;}if(qr.clickError)throw new Error('SYNTHETIC_PRIVATE_CLICK_FAILURE');page.events.push(['official-qr-entry']);}};}};},
      mouse:{async click(x,y){page.events.push(['click',x,y]);},async move(x,y){page.events.push(['move',x,y]);},async down(){page.events.push(['down']);},async up(){page.events.push(['up']);},async wheel(){page.events.push(['wheel']);await onWheel(context);}},keyboard:{async insertText(text){page.events.push(['type',text]);},async press(key){page.events.push(['key',key]);}}};
    context.page=page;contexts.push(context);return context;
  }};
  const worker=new BrowserAccounts(profiles,{launch:async()=>{launches++;return browser;},...options});
  return {worker,contexts,records,writes,setGoto(fn){onGoto=fn;},setWheel(fn){onWheel=fn;},setQr(value){qr={...qr,...value};},launches:()=>launches};
}

// A synthetic blank PNG, not a QR or a platform response. It tests byte handling.
function syntheticPng(width=128,height=width){
  function chunk(type,data){
    const name=Buffer.from(type),body=Buffer.concat([name,data]);let crc=0xffffffff;
    for(const byte of body){crc^=byte;for(let bit=0;bit<8;bit++)crc=(crc>>>1)^((crc&1)?0xedb88320:0);}
    const size=Buffer.alloc(4),checksum=Buffer.alloc(4);size.writeUInt32BE(data.length);checksum.writeUInt32BE((crc^0xffffffff)>>>0);
    return Buffer.concat([size,body,checksum]);
  }
  const header=Buffer.alloc(13);header.writeUInt32BE(width,0);header.writeUInt32BE(height,4);header[8]=8;header[9]=0;
  return Buffer.concat([Buffer.from([137,80,78,71,13,10,26,10]),chunk('IHDR',header),chunk('IDAT',deflateSync(Buffer.alloc((width+1)*height))),chunk('IEND',Buffer.alloc(0))]);
}
function readyQr(extra={}){
  return {official:true,loading:false,failed:false,complete:true,width:128,height:128,src:'data:image/png;base64,'+syntheticPng().toString('base64'),...extra};
}

const pddCookie=(value='1234567890123',extra={})=>({name:'pdd_user_id',value,domain:'.yangkeduo.com',path:'/',expires:-1,...extra});
async function preparedLogin(fake,source='synthetic-a',cookies=[pddCookie()]){
  const login=await fake.worker.login(source),context=fake.contexts.at(-1);
  context.cookieValues=cookies;context.page.currentUrl=OFFICIAL_ORIGIN+'/personal.html';
  return {login,context,result:await fake.worker.check(login.challenge_id,{prepare:true})};
}
test('identity prepare authenticates without replacing the old profile and has no credentials or phone inference',async t=>{
  const original=saved('synthetic-a',4),fake=setup([original]);t.after(()=>fake.worker.close());
  const {login,context,result}=await preparedLogin(fake,'synthetic-a',[pddCookie('19000000123'),{name:'api_uid',value:'SYNTHETIC_VISITOR',domain:'.yangkeduo.com',path:'/'}]);
  assert.equal(result.status,'identity_required');assert.equal(result.base_generation,4);assert.equal(result.account_id,'synthetic-a');
  assert.deepEqual(result.account_identity,{provider_account_id:'19000000123',alias:'',phone_verified_full:'',phone_masked:'',evidence:'account_cookie'});
  assert.equal(Object.hasOwn(result,'credentials'),false);assert.equal(JSON.stringify(result).includes('SYNTHETIC_VISITOR'),false);
  assert.deepEqual(fake.records.get('synthetic-a'),original);assert.equal(fake.contexts[0].closed,false);assert.equal(fake.writes.length,0);
  assert.deepEqual(await fake.worker.check(login.challenge_id,{prepare:true}),result);
  await assert.rejects(()=>fake.worker.input(login.challenge_id,{kind:'type',text:'SYNTHETIC_OTHER_LOGIN'}),error=>error.kind==='identity_required');
  assert.equal(context.closed,false);
});
test('cookies alone, visitor IDs and non-first-party UID cannot establish an authenticated principal',async t=>{
  const fake=setup();t.after(()=>fake.worker.close());const login=await fake.worker.login('synthetic-a'),context=fake.contexts[0];context.cookieValues=[pddCookie()];
  assert.equal((await fake.worker.check(login.challenge_id,{prepare:true})).authenticated,false);assert.equal(fake.writes.length,0);
  context.page.currentUrl=OFFICIAL_ORIGIN+'/personal.html';context.cookieValues=[pddCookie('12345',{domain:'.example.invalid'}),{name:'api_uid',value:'12345678',domain:'.yangkeduo.com',path:'/'}];
  const result=await fake.worker.check(login.challenge_id,{prepare:true});assert.equal(result.account_identity.provider_account_id,'');assert.equal(result.account_identity.evidence,'authenticated_session');
});
test('confirming the original account writes once and releases its page while replay and finish retain encrypted authorization',async t=>{
  const fake=setup([saved('synthetic-a',4)]);t.after(()=>fake.worker.close());const {login,context}=await preparedLogin(fake);
  const result=await fake.worker.commit(login.challenge_id,{destination_account_id:'synthetic-a'});
  assert.equal(result.generation,5);assert.equal(result.account_id,'synthetic-a');assert.deepEqual(fake.writes,['synthetic-a']);assert.equal(fake.contexts[0].closed,true);
  assert.deepEqual(await fake.worker.commit(login.challenge_id,{destination_account_id:'synthetic-a'}),result);assert.equal(fake.writes.length,1);
  assert.deepEqual(await fake.worker.finish(login.challenge_id),{ok:true});assert.equal(context.closed,true);
  await assert.rejects(()=>fake.worker.check(login.challenge_id,{prepare:true}),error=>error.kind==='expired');
  assert.equal((await fake.worker.account('synthetic-a')).context,null);
  assert.equal((await fake.worker.sync('synthetic-a',5)).authenticated,true);
  assert.equal(fake.contexts.at(-1).closed,true);
});
test('moving a prepared login to a new destination keeps the original authorization intact',async t=>{
  const original=saved('synthetic-a',4),fake=setup([original]);t.after(()=>fake.worker.close());const {login,context}=await preparedLogin(fake);
  const result=await fake.worker.commit(login.challenge_id,{destination_account_id:'synthetic-new'});
  assert.equal(result.account_id,'synthetic-new');assert.equal(result.generation,1);assert.deepEqual(fake.writes,['synthetic-new']);
  assert.deepEqual(fake.records.get('synthetic-a'),original);assert.equal((await fake.worker.account('synthetic-a')).generation,4);assert.equal(fake.contexts[0].closed,true);
  assert.equal((await fake.worker.account('synthetic-new')).context,null);
  await assert.rejects(()=>fake.worker.commit(login.challenge_id,{destination_account_id:'synthetic-a'}),error=>error.kind==='stale_generation');
  await fake.worker.finish(login.challenge_id);assert.equal(context.closed,true);assert.equal(fake.records.get('synthetic-new').generation,1);
});
test('already authorized, actively logging-in or changed source generations cannot be overwritten',async t=>{
  for(const mode of ['authorized','active','changed']){
    const fake=setup([saved('synthetic-a',4),...mode==='authorized'?[saved('synthetic-destination',2)]:[]]);t.after(()=>fake.worker.close());
    const {login}=await preparedLogin(fake);
    if(mode==='active')await fake.worker.login('synthetic-destination');
    if(mode==='changed')(await fake.worker.account('synthetic-a')).generation++;
    await assert.rejects(()=>fake.worker.commit(login.challenge_id,{destination_account_id:'synthetic-destination'}),error=>error.kind==='stale_generation');
    assert.equal(fake.writes.length,0);assert.equal(fake.records.get('synthetic-a').generation,4);
  }
});
test('commit requires preparation and rejects changed principal or a new official verification page',async t=>{
  const fake=setup();t.after(()=>fake.worker.close());const login=await fake.worker.login('synthetic-a');
  await assert.rejects(()=>fake.worker.commit(login.challenge_id,{destination_account_id:'synthetic-a'}),error=>error.kind==='identity_required');
  const {login:next,context}=await preparedLogin(fake);
  context.cookieValues=[pddCookie('987654321')];await assert.rejects(()=>fake.worker.commit(next.challenge_id,{destination_account_id:'synthetic-a'}),error=>error.kind==='stale_generation');
  context.cookieValues=[pddCookie()];context.page.currentUrl=OFFICIAL_ORIGIN+'/login_verification.html';
  await assert.rejects(()=>fake.worker.commit(next.challenge_id,{destination_account_id:'synthetic-a'}),error=>error.kind==='verification_required');assert.equal(fake.writes.length,0);
});
test('failed encrypted destination save leaves the original and the candidate available for a controlled retry',async t=>{
  const original=saved('synthetic-a',4),fake=setup([original]);t.after(()=>fake.worker.close());const {login,context}=await preparedLogin(fake),save=fake.worker.profiles.save;
  fake.worker.profiles.save=async()=>{throw new Error('SYNTHETIC_DISK_FAILURE');};
  await assert.rejects(()=>fake.worker.commit(login.challenge_id,{destination_account_id:'synthetic-new'}));
  assert.deepEqual(fake.records.get('synthetic-a'),original);assert.equal(fake.contexts[0].closed,false);assert.equal(context.closed,false);assert.equal((await fake.worker.account('synthetic-new')).generation,0);
  fake.worker.profiles.save=save;assert.equal((await fake.worker.commit(login.challenge_id,{destination_account_id:'synthetic-new'})).generation,1);
});
test('two concurrent candidates cannot claim the same new destination and old committed replay cannot supersede a new generation',async t=>{
  const fake=setup();t.after(()=>fake.worker.close());const left=await preparedLogin(fake,'synthetic-a'),right=await preparedLogin(fake,'synthetic-b');
  const results=await Promise.allSettled([left,right].map(({login})=>fake.worker.commit(login.challenge_id,{destination_account_id:'synthetic-new'})));
  assert.equal(results.filter(result=>result.status==='fulfilled').length,1);assert.equal(results.filter(result=>result.status==='rejected'&&result.reason.kind==='stale_generation').length,1);assert.deepEqual(fake.writes,['synthetic-new']);
  (await fake.worker.account('synthetic-new')).generation++;
  const committed=[left,right].find(({login})=>fake.worker.challenges.get(login.challenge_id).confirmed);
  await assert.rejects(()=>fake.worker.commit(committed.login.challenge_id,{destination_account_id:'synthetic-new'}),error=>error.kind==='stale_generation');
});
test('prepared expiry preserves the original account and authenticated sync identity is optional fixed metadata',async t=>{
  let now=0;const original=saved('synthetic-a',4),fake=setup([original],{clock:()=>now,ttl:100});t.after(()=>fake.worker.close());
  const {login,context}=await preparedLogin(fake);now=101;
  await assert.rejects(()=>fake.worker.commit(login.challenge_id,{destination_account_id:'synthetic-new'}),error=>error.kind==='expired');
  assert.equal(context.closed,true);assert.equal((await fake.worker.account('synthetic-a')).context,null);assert.deepEqual(fake.records.get('synthetic-a'),original);assert.equal(fake.writes.length,0);
  fake.setGoto(async current=>{current.cookieValues=[pddCookie('19000000123'),{name:'api_uid',value:'SYNTHETIC_SECRET',domain:'.yangkeduo.com',path:'/'}];return {orders:[]};});
  const bundle=await fake.worker.sync('synthetic-a',4);
  assert.equal(bundle.authenticated,true);assert.deepEqual(bundle.account_identity,{provider_account_id:'19000000123',alias:'',phone_verified_full:'',phone_masked:'',evidence:'account_cookie'});
  assert.equal(JSON.stringify(bundle.account_identity).includes('SYNTHETIC_SECRET'),false);
});

test('new login uses default desktop identity while keeping the existing frame dimensions',async t=>{
  const fake=setup();t.after(()=>fake.worker.close());const result=await fake.worker.login('synthetic-a'),metadata=fake.contexts[0].metadata;
  assert.deepEqual(result.viewport,{width:390,height:844});assert.deepEqual(metadata.viewport,result.viewport);
  for(const key of ['userAgent','isMobile','hasTouch'])assert.equal(Object.hasOwn(metadata,key),false);
  assert.equal(metadata.locale,'zh-CN');assert.equal(metadata.timezoneId,'Asia/Shanghai');
  assert.equal(result.mode,'web');assert.equal(result.qr_status,'unavailable');assert.equal(fake.writes.length,0);
});
test('official visible decoded QR exposes only the original PNG and never confirms an account',async t=>{
  const fake=setup([],{qrWait:1});t.after(()=>fake.worker.close());fake.setQr({entry:true,present:true,snapshot:readyQr()});
  const login=await fake.worker.login('synthetic-a');assert.equal(login.mode,'qr');assert.equal(login.qr_status,'ready');
  assert.deepEqual(fake.contexts[0].page.events,[['official-qr-entry']]);
  assert.deepEqual(await fake.worker.qrFrame(login.challenge_id),syntheticPng());
  assert.deepEqual(await fake.worker.frame(login.challenge_id),Buffer.from([137,80,78,71]));
  assert.equal((await fake.worker.check(login.challenge_id)).authenticated,false);assert.equal(fake.writes.length,0);
});
test('opening a QR popup while loading never reports ready or exports a placeholder',async t=>{
  const fake=setup([],{qrWait:1});t.after(()=>fake.worker.close());fake.setQr({entry:true,present:true,snapshot:readyQr({loading:true})});
  const login=await fake.worker.login('synthetic-a');assert.equal(login.mode,'web');assert.equal(login.qr_status,'loading');
  await assert.rejects(()=>fake.worker.qrFrame(login.challenge_id),error=>error.kind==='incomplete'&&error.status===409);
  fake.setQr({snapshot:readyQr()});assert.deepEqual(await fake.worker.qrFrame(login.challenge_id),syntheticPng());
  assert.equal(fake.worker.challenges.get(login.challenge_id).mode,'qr');assert.equal(fake.writes.length,0);
});
test('QR failures, unrelated popup, hidden image and malformed/non-square bytes stay in manual web fallback',async t=>{
  const badPng=Buffer.from(syntheticPng());badPng[0]=0;
  for(const snapshot of [readyQr({failed:true}),readyQr({official:false}),readyQr({complete:false}),readyQr({height:127}),
    readyQr({src:'https://example.invalid/not-official.png'}),readyQr({src:'data:image/gif;base64,'+syntheticPng().toString('base64')}),
    readyQr({src:'data:image/png;base64,'+badPng.toString('base64')}),readyQr({src:'data:image/png;base64,'+syntheticPng(128,64).toString('base64')}),
    readyQr({src:readyQr().src+'='}),readyQr({src:'data:image/png;base64,'+'A'.repeat(1000000)})]){
    const fake=setup([],{qrWait:1});t.after(()=>fake.worker.close());fake.setQr({entry:true,present:true,snapshot});
    const login=await fake.worker.login('synthetic-a');assert.equal(login.mode,'web');assert.notEqual(login.qr_status,'ready');
    await assert.rejects(()=>fake.worker.qrFrame(login.challenge_id),error=>error.kind==='incomplete');assert.equal(fake.writes.length,0);
  }
});
test('failed official QR entry click keeps the page usable and does not leak exception text',async t=>{
  const fake=setup([],{qrWait:1});t.after(()=>fake.worker.close());fake.setQr({entry:true,clickError:true});
  const login=await fake.worker.login('synthetic-a');assert.equal(login.mode,'web');assert.equal(login.qr_status,'unavailable');
  assert.equal(JSON.stringify(login).includes('SYNTHETIC_PRIVATE'),false);assert.deepEqual(fake.contexts[0].page.events,[]);
  await fake.worker.input(login.challenge_id,{kind:'click',x:10,y:20});assert.deepEqual(fake.contexts[0].page.events,[['click',10,20]]);
});
test('new desktop QR login does not overwrite an already saved account mobile metadata',async t=>{
  const original=saved('synthetic-a',4),fake=setup([original],{qrWait:1});t.after(()=>fake.worker.close());
  fake.setQr({entry:true,present:true,snapshot:readyQr()});const login=await fake.worker.login('synthetic-a');
  assert.equal((await fake.worker.account('synthetic-a')).metadata.userAgent,'SYNTHETIC_STABLE_UA');assert.equal(Object.hasOwn(fake.contexts[0].metadata,'userAgent'),false);
  assert.deepEqual(fake.records.get('synthetic-a'),original);assert.equal((await fake.worker.check(login.challenge_id)).authenticated,false);
});
test('a QR on an unrelated page and a confirmed or expired challenge cannot be exported',async t=>{
  let now=0;const fake=setup([],{qrWait:1,clock:()=>now,ttl:100});t.after(()=>fake.worker.close());
  fake.setQr({entry:true,present:true,snapshot:readyQr()});const first=await fake.worker.login('synthetic-a');
  fake.contexts[0].page.currentUrl='https://example.invalid/login.html';
  await assert.rejects(()=>fake.worker.qrFrame(first.challenge_id),error=>error.kind==='incomplete');
  now=101;await assert.rejects(()=>fake.worker.qrFrame(first.challenge_id),error=>error.kind==='expired');
  const second=await fake.worker.login('synthetic-a');fake.contexts.at(-1).page.currentUrl=OFFICIAL_ORIGIN+'/personal.html';
  assert.equal((await fake.worker.check(second.challenge_id)).authenticated,true);
  await assert.rejects(()=>fake.worker.qrFrame(second.challenge_id),error=>error.kind==='confirmed');
});
test('new login uses only the official from destination without changing browser verification flags',async t=>{
  const fake=setup();t.after(()=>fake.worker.close());const visited=[];fake.setGoto(async(_context,url)=>{visited.push(url);return {orders:[]};});
  await fake.worker.login('synthetic-a');const loginUrl=new URL(visited[0]);
  assert.equal(loginUrl.origin,OFFICIAL_ORIGIN);assert.equal(loginUrl.pathname,'/login.html');
  assert.deepEqual([...loginUrl.searchParams.keys()],['from']);assert.equal(loginUrl.searchParams.get('from'),OFFICIAL_ORIGIN+'/orders.html?type=0');
  assert.equal(fake.writes.length,0);
});
test('an official default QR home redirect probes orders and confirms only its valid response',async t=>{
  const fake=setup();t.after(()=>fake.worker.close());const visited=[];fake.setGoto(async(_context,url)=>{visited.push(new URL(url).pathname);return {orders:[]};});
  const login=await fake.worker.login('synthetic-a');fake.contexts[0].page.currentUrl=OFFICIAL_ORIGIN+'/index.html?ticket=SYNTHETIC_ONLY';
  assert.equal(fake.writes.length,0);const result=await fake.worker.check(login.challenge_id);
  assert.deepEqual(visited,['/login.html','/orders.html']);assert.equal(result.authenticated,true);assert.equal(result.generation,1);assert.equal(fake.writes.length,1);
});
test('an official home redirect with rejected or malformed orders cannot authenticate or replace saved state',async t=>{
  for(const [body,kind]of [[{error_code:40001},'auth_expired'],[{error_code:45054},'verification_required'],[{orders:null},'schema']]){
    const original=saved('synthetic-a',4),fake=setup([original]);t.after(()=>fake.worker.close());fake.setGoto(async()=>body);
    const login=await fake.worker.login('synthetic-a');fake.contexts.at(-1).page.currentUrl=OFFICIAL_ORIGIN+'/index.html';
    if(kind==='schema')await assert.rejects(()=>fake.worker.check(login.challenge_id),error=>error.kind===kind);
    else {const result=await fake.worker.check(login.challenge_id);assert.equal(result.authenticated,false);assert.equal(result.status,kind==='auth_expired'?'pending':'verification_required');}
    assert.equal(fake.writes.length,0);assert.deepEqual(fake.records.get('synthetic-a'),original);
  }
});
test('foreign home and official extra-verification pages are never redirected to orders by check',async t=>{
  for(const location of ['https://example.invalid/index.html',OFFICIAL_ORIGIN+'/login_verification.html',OFFICIAL_ORIGIN+'/psnl_verification.html']){
    const fake=setup();t.after(()=>fake.worker.close());let navigations=0;fake.setGoto(async()=>{navigations++;return {orders:[]};});
    const login=await fake.worker.login('synthetic-a');fake.contexts[0].page.currentUrl=location;
    const result=await fake.worker.check(login.challenge_id);assert.equal(result.authenticated,false);assert.equal(navigations,1);assert.equal(fake.writes.length,0);
  }
});
test('pending QR login reports a failure overlay despite its still decoded old image and never refreshes it',async t=>{
  const fake=setup([],{qrWait:1});t.after(()=>fake.worker.close());fake.setQr({entry:true,present:true,snapshot:readyQr()});
  const login=await fake.worker.login('synthetic-a');assert.equal(login.mode,'qr');
  fake.setQr({snapshot:readyQr({failed:true})});const result=await fake.worker.check(login.challenge_id);
  assert.equal(result.authenticated,false);assert.equal(result.status,'pending');assert.equal(result.qr_status,'failed');
  assert.equal(JSON.stringify(result).includes('data:image'),false);assert.deepEqual(fake.contexts[0].page.events,[['official-qr-entry']]);assert.equal(fake.writes.length,0);
  await assert.rejects(()=>fake.worker.qrFrame(login.challenge_id),error=>error.kind==='incomplete');
  assert.equal((await fake.worker.check(login.challenge_id)).qr_status,'failed');
});
test('QR observation failure stays a safe pending presentation status while old web challenges are not probed',async t=>{
  const fake=setup([],{qrWait:1});t.after(()=>fake.worker.close());fake.setQr({entry:true,present:true,snapshot:readyQr()});
  const qr=await fake.worker.login('synthetic-a');let reads=0;fake.worker.qrContent=async()=>{reads++;throw new Error('SYNTHETIC_PRIVATE_DOM_FAILURE');};
  const result=await fake.worker.check(qr.challenge_id);assert.equal(result.authenticated,false);assert.equal(result.status,'pending');assert.equal(result.qr_status,'unavailable');assert.equal(reads,1);assert.equal(JSON.stringify(result).includes('SYNTHETIC_PRIVATE'),false);
  fake.worker.openQrLogin=async()=>{};const web=await fake.worker.login('synthetic-b'),webResult=await fake.worker.check(web.challenge_id);
  assert.equal(Object.hasOwn(webResult,'qr_status'),false);assert.equal(reads,1);assert.equal(fake.writes.length,0);
});
test('captured authentication verification and rate errors take priority over optional QR DOM reads',async t=>{
  for(const [body,status,kind]of [[{error_code:40001},200,'auth_expired'],[{error_code:45054},200,'verification_required'],[null,429,'rate_limited']]){
    const original=saved('synthetic-a',4),fake=setup([original],{qrWait:1});t.after(()=>fake.worker.close());fake.setQr({entry:true,present:true,snapshot:readyQr()});
    const login=await fake.worker.login('synthetic-a');let reads=0;fake.worker.qrContent=async()=>{reads++;throw new Error('SYNTHETIC_PRIVATE_DOM_FAILURE');};
    fake.contexts.at(-1).emit(body,status);await Promise.resolve();await Promise.resolve();
    if(kind==='rate_limited')await assert.rejects(()=>fake.worker.check(login.challenge_id),error=>error.kind===kind);
    else {const result=await fake.worker.check(login.challenge_id);assert.equal(result.authenticated,false);assert.equal(result.status,kind==='auth_expired'?'pending':'verification_required');assert.equal(Object.hasOwn(result,'qr_status'),false);}
    assert.equal(reads,0);assert.equal(fake.writes.length,0);assert.deepEqual(fake.records.get('synthetic-a'),original);
  }
});

test('starting worker is lazy and login context never reuses another account cookies',async t=>{
  const fake=setup();t.after(()=>fake.worker.close());assert.equal(fake.launches(),0);
  const first=await fake.worker.login('synthetic-a'),second=await fake.worker.login('synthetic-b');
  assert.match(first.challenge_id,/^[a-f0-9]{48}$/);assert.notEqual(first.challenge_id,second.challenge_id);assert.equal(fake.contexts.length,2);assert.notEqual(fake.contexts[0],fake.contexts[1]);
  assert.equal(Object.hasOwn(fake.contexts[0].metadata,'storageState'),false);assert.deepEqual(fake.contexts[0].page.events,[]);assert.equal(fake.writes.length,0);
});
test('login URL or existing cookies alone do not confirm authentication or replace old encrypted state',async t=>{
  const original=saved('synthetic-a',4),fake=setup([original]);t.after(()=>fake.worker.close());
  const login=await fake.worker.login('synthetic-a');assert.deepEqual(fake.records.get('synthetic-a'),original);
  const result=await fake.worker.check(login.challenge_id);assert.equal(result.authenticated,false);assert.equal(fake.writes.length,0);assert.deepEqual(fake.records.get('synthetic-a'),original);
});
test('only valid official order response commits generation and restores stable metadata/IndexedDB',async t=>{
  const fake=setup([saved('synthetic-a',4)]);t.after(()=>fake.worker.close());const login=await fake.worker.login('synthetic-a');
  const temp=fake.contexts.at(-1);temp.page.currentUrl=OFFICIAL_ORIGIN+'/personal.html';const result=await fake.worker.check(login.challenge_id);
  assert.equal(result.authenticated,true);assert.equal(result.generation,5);assert.equal(fake.records.get('synthetic-a').generation,5);assert.equal(fake.contexts[0].closed,true);assert.equal(temp.closed,true);
  assert.deepEqual(temp.storageOptions,[{indexedDB:true}]);assert.equal(fake.records.get('synthetic-a').session_storage[0].values.synthetic,'SYNTHETIC_SESSION');
  await assert.rejects(()=>fake.worker.frame(login.challenge_id),error=>error.kind==='confirmed');
});
test('malformed order response is not authenticated and does not save any profile',async t=>{
  const fake=setup();fake.setGoto(async()=>({orders:[{}]}));t.after(()=>fake.worker.close());const login=await fake.worker.login('synthetic-a');fake.contexts[0].page.currentUrl=OFFICIAL_ORIGIN+'/personal.html';
  await assert.rejects(()=>fake.worker.check(login.challenge_id),error=>error.kind==='schema');assert.equal(fake.writes.length,0);
});
test('check preserves rate limits and upstream/schema categories as typed errors',async t=>{
  for(const [raw,kind]of [[{error_code:40002},'upstream_error'],[{orders:null},'schema']]){
    const fake=setup();t.after(()=>fake.worker.close());fake.setGoto(async()=>raw);const login=await fake.worker.login('synthetic-a');fake.contexts[0].page.currentUrl=OFFICIAL_ORIGIN+'/personal.html';
    await assert.rejects(()=>fake.worker.check(login.challenge_id),error=>error.kind===kind);assert.equal(fake.writes.length,0);
  }
  const fake=setup();t.after(()=>fake.worker.close());const login=await fake.worker.login('synthetic-a');fake.contexts[0].emit(null,429);await Promise.resolve();await Promise.resolve();
  await assert.rejects(()=>fake.worker.check(login.challenge_id),error=>error.kind==='rate_limited');assert.equal(fake.writes.length,0);
});
test('an earlier anonymous failure cannot poison a later valid official login',async t=>{
  const fake=setup();t.after(()=>fake.worker.close());const login=await fake.worker.login('synthetic-a');
  fake.contexts[0].emit({error_code:40001});await Promise.resolve();await Promise.resolve();
  fake.contexts[0].page.currentUrl=OFFICIAL_ORIGIN+'/personal.html';const result=await fake.worker.check(login.challenge_id);
  assert.equal(result.authenticated,true);assert.equal(result.generation,1);
});
test('failed encrypted commit leaves the old generation/context intact',async t=>{
  const original=saved('synthetic-a',4),fake=setup([original]);t.after(()=>fake.worker.close());const login=await fake.worker.login('synthetic-a');
  fake.contexts.at(-1).page.currentUrl=OFFICIAL_ORIGIN+'/personal.html';fake.worker.profiles.save=async()=>{throw new Error('SYNTHETIC_STORE_FAILURE');};
  await assert.rejects(()=>fake.worker.check(login.challenge_id));assert.deepEqual(fake.records.get('synthetic-a'),original);assert.equal((await fake.worker.account('synthetic-a')).generation,4);assert.equal(fake.contexts[0].closed,false);
});
test('expired challenge closes only its temporary context and leaves old verified state unchanged',async t=>{
  let now=0;const original=saved('synthetic-a',3),fake=setup([original],{clock:()=>now,ttl:100});t.after(()=>fake.worker.close());const login=await fake.worker.login('synthetic-a');
  now=101;await assert.rejects(()=>fake.worker.frame(login.challenge_id),error=>error.kind==='expired');assert.equal(fake.contexts.at(-1).closed,true);assert.equal((await fake.worker.account('synthetic-a')).context,null);assert.deepEqual(fake.records.get('synthetic-a'),original);
});
test('new login invalidates older challenge and cannot overwrite newer verified generation',async t=>{
  const fake=setup([saved('synthetic-a',2)]);t.after(()=>fake.worker.close());const first=await fake.worker.login('synthetic-a'),second=await fake.worker.login('synthetic-a');
  await assert.rejects(()=>fake.worker.check(first.challenge_id),error=>['expired','stale_generation'].includes(error.kind));
  fake.contexts.at(-1).page.currentUrl=OFFICIAL_ORIGIN+'/personal.html';assert.equal((await fake.worker.check(second.challenge_id)).generation,3);assert.equal(fake.records.get('synthetic-a').generation,3);
});
test('commit CAS refuses a challenge whose original account generation has changed',async t=>{
  const fake=setup([saved('synthetic-a',2)]);t.after(()=>fake.worker.close());const login=await fake.worker.login('synthetic-a');fake.contexts.at(-1).page.currentUrl=OFFICIAL_ORIGIN+'/personal.html';
  const account=await fake.worker.account('synthetic-a');account.generation=3;
  await assert.rejects(()=>fake.worker.check(login.challenge_id),error=>error.kind==='stale_generation');assert.equal(fake.records.get('synthetic-a').generation,2);
});
test('saved accounts do not launch Chromium until restoration and contexts use only their own state/sessionStorage',async t=>{
  const fake=setup([saved('synthetic-a',2),saved('synthetic-b',6)]);t.after(()=>fake.worker.close());const left=await fake.worker.account('synthetic-a'),right=await fake.worker.account('synthetic-b');
  assert.equal(fake.launches(),0);assert.equal(fake.contexts.length,0);
  await fake.worker.restoreContext(left);await fake.worker.restoreContext(right);
  assert.equal(fake.contexts[0].metadata.storageState.cookies[0].value,'synthetic-a');assert.equal(fake.contexts[1].metadata.storageState.cookies[0].value,'synthetic-b');
  assert.equal(fake.contexts[0].metadata.userAgent,'SYNTHETIC_STABLE_UA');assert.equal(fake.contexts[0].init.arg.entries[0].origin,OFFICIAL_ORIGIN);
});
test('sync generation mismatch returns before any browser query',async t=>{
  const fake=setup([saved('synthetic-a',4)]);t.after(()=>fake.worker.close());let navigations=0;fake.setGoto(async()=>{navigations++;return {orders:[]};});
  await assert.rejects(()=>fake.worker.sync('synthetic-a',3),error=>error.kind==='stale_generation');assert.equal(navigations,0);assert.equal(fake.writes.length,0);
});
test('explicit empty successful sync completes and only saves encrypted state through its store',async t=>{
  const fake=setup([saved('synthetic-a',4)]);t.after(()=>fake.worker.close());const result=await fake.worker.sync('synthetic-a',4);
  assert.equal(result.complete,true);assert.equal(result.authenticated,true);assert.deepEqual(result.orders,[]);assert.equal(result.pages[0].terminal,true);assert.equal(fake.writes.length,1);
  assert.equal(JSON.stringify(result).includes('SYNTHETIC_SESSION'),false);assert.equal(JSON.stringify(result).includes('cookies'),false);
});

test('repeated queries close pages, release result promises and reload the same encrypted generation without new login',async t=>{
  let now=0;const fake=setup([saved('synthetic-a',4),saved('synthetic-b',6)],{clock:()=>now});t.after(()=>fake.worker.close());
  for(const [id,version]of [['synthetic-a',4],['synthetic-b',6],['synthetic-a',4]]){
    const result=await fake.worker.sync(id,version);assert.equal(result.authenticated,true);
    const account=await fake.worker.account(id);assert.equal(account.context,null);assert.equal(account.page,null);
    assert.equal(await account.queue,undefined);assert.equal(fake.worker.resources().live_contexts,0);
    assert.equal(account.savedProfile.generation,version);assert(fake.contexts.every(context=>context.closed));
  }
  assert.equal(fake.launches(),1);assert.equal(fake.worker.challenges.size,0);
  now=15000;await fake.worker.cleanup();assert.equal(fake.worker.resources().browser_running,false);
  assert.equal((await fake.worker.sync('synthetic-b',6)).authenticated,true);assert.equal(fake.launches(),2);
  assert.equal(fake.records.get('synthetic-b').generation,6);assert.equal(fake.worker.resources().live_contexts,0);
});

test('failed query closes its page and cannot overwrite the safe restore snapshot through context options',async t=>{
  const original=saved('synthetic-a',4),fake=setup([original]);t.after(()=>fake.worker.close());
  fake.setGoto(async context=>{context.metadata.storageState.cookies[0].value='SYNTHETIC_UNVERIFIED';return {error_code:45054};});
  await assert.rejects(()=>fake.worker.sync('synthetic-a',4),error=>error.kind==='verification_required');
  const account=await fake.worker.account('synthetic-a');assert.equal(account.context,null);assert.equal(account.page,null);
  assert.equal(account.savedProfile.storage_state.cookies[0].value,'synthetic-a');assert.deepEqual(fake.records.get('synthetic-a'),original);
  assert.equal(fake.worker.resources().live_contexts,0);assert(fake.contexts.every(context=>context.closed));
  assert.equal(await account.queue,undefined);
});

test('confirmed challenge discards live capture/page objects but preserves replay proof until finish',async t=>{
  const fake=setup();t.after(()=>fake.worker.close());const {login}=await preparedLogin(fake);
  const result=await fake.worker.commit(login.challenge_id,{destination_account_id:'synthetic-a'}),challenge=fake.worker.challenges.get(login.challenge_id);
  for(const key of ['capture','page','context','detach'])assert.equal(challenge[key],null);
  assert.equal(await challenge.queue,undefined);assert.equal(fake.worker.resources().live_contexts,0);
  assert.deepEqual(await fake.worker.check(login.challenge_id),result);assert.equal(fake.writes.length,1);
});
test('verification during sync is explicit, leaves saved session intact and does not block another account',async t=>{
  const original=saved('synthetic-a',2),fake=setup([original,saved('synthetic-b',6)]);t.after(()=>fake.worker.close());
  fake.setGoto(async context=>context.metadata.storageState?.cookies[0].value==='synthetic-a'?{error_code:45054}:{orders:[]});
  await assert.rejects(()=>fake.worker.sync('synthetic-a',2),error=>error.kind==='verification_required');assert.deepEqual(fake.records.get('synthetic-a'),original);assert.equal((await fake.worker.sync('synthetic-b',6)).complete,true);
});
test('account queues are independent while one natural page is still pending',async t=>{
  const fake=setup([saved('synthetic-a',2),saved('synthetic-b',6)]);t.after(()=>fake.worker.close());let release,entered;
  const waiting=new Promise(resolve=>{entered=resolve;});fake.setGoto(async context=>{if(context.metadata.storageState?.cookies[0].value==='synthetic-a'){entered();await new Promise(resolve=>{release=resolve;});}return {orders:[]};});
  const first=fake.worker.sync('synthetic-a',2);await waiting;
  const second=await fake.worker.sync('synthetic-b',6);assert.equal(second.complete,true);release();assert.equal((await first).complete,true);
});
test('human input maps bounded actions only and never sends implicit typing/clicks on its own',async t=>{
  const fake=setup();t.after(()=>fake.worker.close());const login=await fake.worker.login('synthetic-a'),context=fake.contexts[0];assert.deepEqual(context.page.events,[]);
  await fake.worker.input(login.challenge_id,{kind:'click',x:10,y:20});await fake.worker.input(login.challenge_id,{kind:'type',text:'SYNTHETIC_ONLY'});await fake.worker.input(login.challenge_id,{kind:'key',key:'Tab'});
  assert.deepEqual(context.page.events,[['click',10,20],['type','SYNTHETIC_ONLY'],['key','Tab']]);
  await assert.rejects(()=>fake.worker.input(login.challenge_id,{kind:'evaluate',script:'bad'}),WorkerError);
});

const oneOrder={orders:[{order_sn:'SYNTHETIC_ORDER',offset:'SYNTHETIC_CURSOR'}]};
function rotate(context){context.metadata.storageState.cookies[0].value='SYNTHETIC_UPDATED_SESSION';}

test('budget partial after a trusted list persists normal rolling session state without claiming complete',async t=>{
  const fake=setup([saved('synthetic-a',2)],{syncBudget:1});t.after(()=>fake.worker.close());
  fake.setGoto(async context=>{context.emit(oneOrder);rotate(context);await new Promise(resolve=>setTimeout(resolve,10));});
  const result=await fake.worker.sync('synthetic-a',2);
  assert.equal(result.complete,false);assert.equal(result.orders.length,1);assert.equal(fake.writes.length,1);
  assert.equal(fake.records.get('synthetic-a').storage_state.cookies[0].value,'SYNTHETIC_UPDATED_SESSION');
  assert.equal(JSON.stringify(result).includes('SYNTHETIC_UPDATED_SESSION'),false);
});

test('detail network partial drains, detaches, drains and saves only the same account generation',async t=>{
  const fake=setup([saved('synthetic-a',2)],{maxPages:1,maxOrders:1}),trace=[];t.after(()=>fake.worker.close());
  const watch=fake.worker.watch.bind(fake.worker),drain=fake.worker.drain.bind(fake.worker),save=fake.worker.save.bind(fake.worker);
  fake.worker.watch=(context,capture)=>{const detach=watch(context,capture);return()=>{trace.push('detach');detach();};};
  fake.worker.drain=async capture=>{trace.push('drain');await drain(capture);};
  fake.worker.save=async account=>{trace.push('save');await save(account);};
  fake.setGoto(async(context,url)=>{rotate(context);if(new URL(url).pathname==='/orders.html')return oneOrder;throw new Error('SYNTHETIC_DETAIL_NETWORK_FAILURE');});
  const result=await fake.worker.sync('synthetic-a',2),savedAt=trace.indexOf('save');
  assert.equal(result.complete,false);assert.equal(fake.writes.length,1);
  assert.deepEqual(trace.slice(savedAt-3,savedAt+1),['drain','detach','drain','save']);
  assert.equal(fake.records.get('synthetic-a').generation,2);
  assert.equal(fake.records.get('synthetic-a').storage_state.cookies[0].value,'SYNTHETIC_UPDATED_SESSION');
});

test('auth, verification and rate errors after a trusted list never save partial-session snapshots',async t=>{
  for(const [raw,status,kind]of [[{error_code:40001},200,'auth_expired'],[{error_code:45054},200,'verification_required'],[null,429,'rate_limited']]){
    const original=saved('synthetic-a',2),fake=setup([original],{maxPages:1,maxOrders:1});t.after(()=>fake.worker.close());
    fake.setGoto(async(context,url)=>{rotate(context);if(new URL(url).pathname==='/orders.html')return oneOrder;context.emit(raw,status);throw new Error('SYNTHETIC_DETAIL_FAILED');});
    await assert.rejects(()=>fake.worker.sync('synthetic-a',2),error=>error.kind===kind);
    assert.equal(fake.writes.length,0);assert.deepEqual(fake.records.get('synthetic-a'),original);
  }
});

test('a late authentication body must finish before partial save and leaves the old snapshot intact',async t=>{
  const original=saved('synthetic-a',2),fake=setup([original],{maxPages:1,maxOrders:1});t.after(()=>fake.worker.close());
  fake.setGoto(async(context,url)=>{
    rotate(context);if(new URL(url).pathname==='/orders.html')return oneOrder;
    let release;const body=new Promise(resolve=>{release=resolve;});context.emit(null,200,{body:()=>body});
    setImmediate(()=>release(Buffer.from(JSON.stringify({error_code:40001}))));
    throw new Error('SYNTHETIC_DETAIL_FAILED_BEFORE_BODY');
  });
  await assert.rejects(()=>fake.worker.sync('synthetic-a',2),error=>error.kind==='auth_expired');
  assert.equal(fake.writes.length,0);assert.deepEqual(fake.records.get('synthetic-a'),original);
});

test('authentication observed in the final drain still prevents partial persistence',async t=>{
  const original=saved('synthetic-a',2),fake=setup([original],{maxPages:1,maxOrders:1});t.after(()=>fake.worker.close());
  const drain=fake.worker.drain.bind(fake.worker);let count=0;
  fake.worker.drain=async capture=>{if(++count===3)capture.recordFailure(new WorkerError('auth_expired','合成晚到认证失败',401));await drain(capture);};
  fake.setGoto(async(context,url)=>{rotate(context);if(new URL(url).pathname==='/orders.html')return oneOrder;throw new Error('SYNTHETIC_DETAIL_FAILED');});
  await assert.rejects(()=>fake.worker.sync('synthetic-a',2),error=>error.kind==='auth_expired');
  assert.equal(count,3);assert.equal(fake.writes.length,0);assert.deepEqual(fake.records.get('synthetic-a'),original);
});

test('either unsettled partial drain preserves old encrypted state and returns only partial data',async t=>{
  for(const failAt of [2,3]){
    const original=saved('synthetic-a',2),fake=setup([original],{maxPages:1,maxOrders:1});t.after(()=>fake.worker.close());
    const drain=fake.worker.drain.bind(fake.worker);let count=0;
    fake.worker.drain=async capture=>{if(++count===failAt)throw new WorkerError('incomplete','合成请求未完整结束');await drain(capture);};
    fake.setGoto(async(context,url)=>{rotate(context);if(new URL(url).pathname==='/orders.html')return oneOrder;throw new Error('SYNTHETIC_DETAIL_FAILED');});
    const result=await fake.worker.sync('synthetic-a',2);
    assert.equal(result.complete,false);assert.equal(fake.writes.length,0);assert.deepEqual(fake.records.get('synthetic-a'),original);
    assert.ok(result.warnings.some(text=>text.includes('未覆盖原有加密会话')));
  }
});

test('unknown response failures or a redirected login page are not partial renewal evidence',async t=>{
  for(const mode of ['unknown_response','login_redirect']){
    const original=saved('synthetic-a',2),fake=setup([original],{maxPages:1,maxOrders:1});t.after(()=>fake.worker.close());
    fake.setGoto(async(context,url)=>{
      rotate(context);if(new URL(url).pathname==='/orders.html')return oneOrder;
      if(mode==='unknown_response')context.emit({error_code:40002});
      else context.page.currentUrl=OFFICIAL_ORIGIN+'/login.html';
      throw new Error('SYNTHETIC_UNCERTAIN_DETAIL');
    });
    const result=await fake.worker.sync('synthetic-a',2);
    assert.equal(result.complete,false);assert.equal(fake.writes.length,0);assert.deepEqual(fake.records.get('synthetic-a'),original);
  }
});

test('a changed account generation, context or page cannot receive a stale partial save',async t=>{
  for(const mode of ['generation','context','page']){
    const original=saved('synthetic-a',2),fake=setup([original],{maxPages:1,maxOrders:1});t.after(()=>fake.worker.close());
    fake.setGoto(async(context,url)=>{
      if(new URL(url).pathname==='/orders.html')return oneOrder;
      const account=await fake.worker.account('synthetic-a');
      if(mode==='generation')account.generation++;
      else if(mode==='context')account.context={async close(){}};
      else account.page={};
      throw new Error('SYNTHETIC_CONTEXT_CHANGED');
    });
    await assert.rejects(()=>fake.worker.sync('synthetic-a',2),error=>error.kind==='stale_generation');
    assert.equal(fake.writes.length,0);assert.deepEqual(fake.records.get('synthetic-a'),original);
  }
});

test('partial persistence failure returns safe partial warnings without leaking exceptions or retrying save',async t=>{
  const original=saved('synthetic-a',2),fake=setup([original],{maxPages:1,maxOrders:1});t.after(()=>fake.worker.close());let attempts=0;
  fake.worker.profiles.save=async()=>{attempts++;throw new Error('SYNTHETIC_PRIVATE_FILESYSTEM_VALUE');};
  fake.setGoto(async(context,url)=>{if(new URL(url).pathname==='/orders.html')return oneOrder;throw new Error('SYNTHETIC_DETAIL_FAILED');});
  const result=await fake.worker.sync('synthetic-a',2);
  assert.equal(result.complete,false);assert.equal(attempts,1);assert.deepEqual(fake.records.get('synthetic-a'),original);
  assert.ok(result.warnings.some(text=>text.includes('会话更新未能保存')));
  assert.equal(JSON.stringify(result).includes('SYNTHETIC_PRIVATE_FILESYSTEM_VALUE'),false);
});

test('SSR first screen joins actual nonzero XHR and reads detail plus official shipping document code without detail XHR',async t=>{
  const fake=setup([saved('synthetic-a',2)]),visited=[];t.after(()=>fake.worker.close());
  fake.setGoto(async(context,value)=>{
    const url=new URL(value);visited.push(url.pathname);context.showExpress=url.pathname==='/order.html';
    if(url.pathname==='/orders.html'){
      context.documentData={type:'all',useV4Api:true,orders:[{orderSn:'SYNTHETIC-FIRST',offset:'SYNTHETIC-SSR-CURSOR',expressInfo:{trackingNumber:'SYNTHETIC-WAYBILL-FIRST'}}]};
      context.emit({orders:[{order_sn:'SYNTHETIC-SECOND',offset:'SYNTHETIC-XHR-CURSOR'}]},200,{postData:{type:'all',page:1,size:10,offset:'SYNTHETIC-SSR-CURSOR'}});return;
    }
    const id=url.searchParams.get('order_sn');
    if(url.pathname==='/order.html')context.documentData={orderSn:id,expressInfo:{trackingNumber:'SYNTHETIC-WAYBILL-'+id,traces:[{info:'合成运输',timestamp:123}]}};
    if(url.pathname==='/goods_express.html')context.documentData={traceData:{errorCode:0,verifyAuthToken:'SYNTHETIC_PRIVATE_VERIFY',shipping:{orderSn:id,trackingNumber:'SYNTHETIC-WAYBILL-'+id,shippingName:'合成承运商',traces:Array.from({length:14},(_,index)=>({info:'合成物流事件',timestamp:100+index}))}},cabinetData:{code:'SYNTHETIC-PICKUP',address:'合成柜机'}};
  });
  fake.setWheel(async context=>context.emit({orders:[]},200,{postData:{type:'all',page:1,size:10,offset:'SYNTHETIC-XHR-CURSOR'}}));
  const result=await fake.worker.sync('synthetic-a',2);
  assert.equal(result.complete,true);assert.equal(result.orders.length,2);assert.equal(result.pages.length,2);assert.equal(result.pages[0].offset,'SYNTHETIC-SSR-CURSOR');assert.equal(result.bootstrap.count,1);
  assert.deepEqual(result.details.map(entry=>entry.order_sn),['SYNTHETIC-FIRST','SYNTHETIC-SECOND']);assert.equal(result.shipments.length,2);
  assert.equal(result.shipments[0].raw.store.traceData.shipping.traces.length,14);assert.equal(result.shipments[0].raw.store.cabinetData.code,'SYNTHETIC-PICKUP');
  assert.equal(result.shipments[0].source,'document');assert.equal(JSON.stringify(result).includes('SYNTHETIC_PRIVATE_VERIFY'),false);
  assert.deepEqual(visited,['/orders.html','/order.html','/goods_express.html','/order.html','/goods_express.html']);assert.equal(fake.writes.length,1);
});
test('document bootstrap alone cannot confirm or replace an authorization',async t=>{
  const fake=setup();t.after(()=>fake.worker.close());const login=await fake.worker.login('synthetic-a'),challenge=fake.worker.challenges.get(login.challenge_id);
  challenge.page.currentUrl=OFFICIAL_ORIGIN+'/orders.html?type=0';challenge.context.documentData={type:'all',useV4Api:true,orders:[{orderSn:'SYNTHETIC-FIRST',offset:'SYNTHETIC-CURSOR'}]};
  assert.ok(await fake.worker.captureDocument(challenge.page,challenge.capture,'list'));challenge.page.currentUrl=OFFICIAL_ORIGIN+'/login.html';
  assert.equal((await fake.worker.check(login.challenge_id)).authenticated,false);assert.equal(fake.writes.length,0);
});
test('pagination reserves time for first-screen logistics and returns partial rather than consuming the whole budget on history',async t=>{
  const fake=setup([saved('synthetic-a',2)],{syncBudget:1200,maxOrders:2}),details=[];t.after(()=>fake.worker.close());
  fake.setGoto(async(context,value)=>{
    const url=new URL(value);context.showExpress=false;
    if(url.pathname==='/orders.html'){
      context.documentData={type:'all',useV4Api:true,orders:[{orderSn:'SYNTHETIC-FIRST',offset:'SYNTHETIC-SSR'}]};
      context.emit({orders:[{order_sn:'SYNTHETIC-SECOND',offset:'SYNTHETIC-XHR'}]},200,{postData:{type:'all',page:1,size:10,offset:'SYNTHETIC-SSR'}});return;
    }
    if(url.pathname==='/order.html'){const id=url.searchParams.get('order_sn');details.push(id);context.documentData={orderSn:id,orderGoods:[]};}
  });
  fake.setWheel(async context=>{await new Promise(resolve=>setTimeout(resolve,450));context.emit({orders:[{order_sn:'SYNTHETIC-THIRD',offset:'SYNTHETIC-NEXT'}]},200,{postData:{type:'all',page:1,size:10,offset:'SYNTHETIC-XHR'}});});
  // Avoid the separate maxOrders limit so this test exercises the time reserve.
  fake.worker.maxOrders=10;
  const result=await fake.worker.sync('synthetic-a',2);assert.equal(result.complete,false);assert.equal(details[0],'SYNTHETIC-FIRST');assert.equal(result.details.length,3);
  assert.ok(result.warnings.some(message=>message.includes('先查询已取得订单')));assert.equal(fake.writes.length,1);
});

test('detail priority reserves every third attempt for history and rotates both tails across short rounds',()=>{
  const orders=[...['ACTIVE_A','ACTIVE_B','ACTIVE_C'].map(order_sn=>({order_sn,order_status_prompt:'待收货'})),
    ...['HISTORY_A','HISTORY_B','HISTORY_C','HISTORY_D'].map(order_sn=>({order_sn,order_status_prompt:'交易成功'}))];
  let state;const attempted=[];
  // Each synthetic round can begin only one detail. Unattempted plan entries
  // must not advance either cursor or erase the historical lane's reservation.
  for(let round=0;round<12;round++){
    const item=detailPlan(orders,state)[0];attempted.push(item.id);state=item.next;
  }
  assert.deepEqual(attempted,['ACTIVE_A','ACTIVE_B','HISTORY_A','ACTIVE_C','ACTIVE_A','HISTORY_B',
    'ACTIVE_B','ACTIVE_C','HISTORY_C','ACTIVE_A','ACTIVE_B','HISTORY_D']);
  assert.equal(new Set(attempted).size,7);
  assert.equal(orders[3].order_status_prompt,'交易成功');
});

test('detail plan survives disappeared cursors, missing lanes and malformed saved metadata without dropping orders',()=>{
  const orders=[{orderSn:'SYNTHETIC_NEW',orderStatusPrompt:'待收货'},{order_sn:'SYNTHETIC_OLD',order_status_prompt:'交易成功'}];
  for(const previous of [null,{version:1,turn:2,priority_after:'GONE',history_after:'GONE'},
    {version:1,turn:9,priority_after:[],history_after:'bad\nvalue'}]){
    const plan=detailPlan(orders,previous);assert.equal(plan.length,2);
    assert.deepEqual(new Set(plan.map(item=>item.id)),new Set(['SYNTHETIC_NEW','SYNTHETIC_OLD']));
  }
  assert.deepEqual(detailPlan([orders[1]],{version:1,turn:0,priority_after:'',history_after:''}).map(item=>item.id),['SYNTHETIC_OLD']);
});

test('partial detail failure advances encrypted rotation across rounds and worker restoration without changing authorization',async t=>{
  const orders=[{order_sn:'ACTIVE_A',offset:'CURSOR_A',order_status_prompt:'待收货'},
    {order_sn:'ACTIVE_B',offset:'CURSOR_B',order_status_prompt:'运输中'},
    {order_sn:'HISTORY_A',offset:'CURSOR_C',order_status_prompt:'交易成功'},
    {order_sn:'HISTORY_B',offset:'CURSOR_D',order_status_prompt:'交易成功'}];
  const visited=[],original=saved('synthetic-a',7);
  let fake=setup([original],{maxOrders:orders.length});t.after(()=>fake.worker.close());
  const install=instance=>instance.setGoto(async(_context,value)=>{
    const url=new URL(value);if(url.pathname==='/orders.html')return {orders};
    visited.push(url.searchParams.get('order_sn'));
    throw new WorkerError('network_error','合成详情读取未完成');
  });
  install(fake);
  for(let round=0;round<3;round++){
    const result=await fake.worker.sync('synthetic-a',7);
    assert.equal(result.complete,false);assert.equal(result.coverage.detail_stop,'network_error');
    assert.equal(result.coverage.details_attempted,1);assert.equal(result.coverage.pagination_stop,'order_limit');
    assert.equal(result.orders.length,4);assert.equal(result.authenticated,true);
    assert.equal(Object.hasOwn(result,'detail_rotation'),false);
  }
  const restored=structuredClone(fake.records.get('synthetic-a'));
  assert.equal(restored.generation,7);assert.deepEqual(restored.metadata,original.metadata);
  assert.deepEqual(restored.storage_state,original.storage_state);
  assert.deepEqual(restored.detail_rotation,{version:1,turn:0,priority_after:'ACTIVE_B',history_after:'HISTORY_A'});
  await fake.worker.close();fake=setup([restored],{maxOrders:orders.length});install(fake);
  for(let round=0;round<3;round++)assert.equal((await fake.worker.sync('synthetic-a',7)).complete,false);
  assert.deepEqual(visited,['ACTIVE_A','ACTIVE_B','HISTORY_A','ACTIVE_A','ACTIVE_B','HISTORY_B']);
  assert.equal(fake.records.get('synthetic-a').generation,7);
});

test('a completed list followed by detail budget exhaustion keeps captured detail and its separate coverage evidence',async t=>{
  let now=1000;t.mock.method(Date,'now',()=>now);
  const fake=setup([saved('synthetic-a',2)],{syncBudget:100}),visited=[];t.after(()=>fake.worker.close());
  const orders=[{order_sn:'SYNTHETIC_FIRST',offset:'CURSOR_A'}, {order_sn:'SYNTHETIC_TAIL',offset:'CURSOR_B'}];
  fake.setGoto(async(context,value)=>{
    const url=new URL(value);if(url.pathname==='/orders.html')return {orders};
    const id=url.searchParams.get('order_sn');
    visited.push(id);
    context.documentData={orderSn:id,orderGoods:[]};
  });
  const account=await fake.worker.account('synthetic-a');await fake.worker.restoreContext(account);const locator=account.page.locator;
  account.page.locator=selector=>selector==='a[href]'?{async evaluateAll(){now=1101;return [];}}:locator(selector);
  fake.setWheel(async context=>context.emit({orders:[]},200,{postData:{type:'all',page:1,size:10,offset:'CURSOR_B'}}));
  const result=await fake.worker.sync('synthetic-a',2);
  assert.equal(result.complete,false);assert.equal(result.pages.at(-1).terminal,true);
  assert.deepEqual(result.details.map(item=>item.order_sn),['SYNTHETIC_FIRST']);
  assert.equal(result.orders.length,2);assert.equal(result.coverage.pagination_stop,'explicit_end');
  assert.equal(result.coverage.detail_stop,'time_budget');assert.equal(result.coverage.details_attempted,1);
  assert.equal(result.coverage.detail_orders_observed,1);assert.equal(fake.writes.length,1);
  assert.equal(fake.records.get('synthetic-a').detail_rotation.priority_after,'SYNTHETIC_FIRST');
  assert.deepEqual(visited,['SYNTHETIC_FIRST']);
});

test('failed encrypted rotation commit does not advance the in-memory cursor used by the next round',async t=>{
  const original=saved('synthetic-a',2),fake=setup([original],{maxOrders:2}),attempted=[];t.after(()=>fake.worker.close());
  const orders=[{order_sn:'SYNTHETIC_FIRST',offset:'A'},{order_sn:'SYNTHETIC_SECOND',offset:'B'}];
  fake.worker.profiles.save=async()=>{throw new Error('SYNTHETIC_PRIVATE_SAVE_ERROR');};
  fake.setGoto(async(_context,value)=>{const url=new URL(value);if(url.pathname==='/orders.html')return {orders};attempted.push(url.searchParams.get('order_sn'));throw new WorkerError('network_error','合成读取未完成');});
  for(let round=0;round<2;round++)assert.equal((await fake.worker.sync('synthetic-a',2)).complete,false);
  assert.deepEqual(attempted,['SYNTHETIC_FIRST','SYNTHETIC_FIRST']);assert.deepEqual(fake.records.get('synthetic-a'),original);
});

test('cached sync diagnostic is read-only, requires a completed ordinary observation and never launches a browser',async t=>{
  const fake=setup([saved('synthetic-a',2)]);t.after(()=>fake.worker.close());
  assert.throws(()=>fake.worker.diagnostic('synthetic-a'),error=>error.kind==='not_available');
  assert.equal(fake.launches(),0);assert.equal(fake.contexts.length,0);assert.equal(fake.writes.length,0);
  const bundle=await fake.worker.sync('synthetic-a',2),before=fake.writes.length;
  const first=fake.worker.diagnostic('synthetic-a');assert.equal(first.authenticated,true);assert.equal(first.complete,true);
  assert.equal(first.captured_at,bundle.captured_at);assert.deepEqual(first.counts,{orders:0,detail_orders:0,shipping_orders:0,orders_without_shipping:0});
  first.counts.orders=999;assert.equal(fake.worker.diagnostic('synthetic-a').counts.orders,0);
  assert.equal(fake.writes.length,before);assert.throws(()=>fake.worker.diagnostic('../synthetic-a'),error=>error.kind==='invalid_input');
});

test('a successful new authorization clears only that accounts cached prior-generation diagnostic',async t=>{
  const fake=setup([saved('synthetic-a',2),saved('synthetic-b',4)]);t.after(()=>fake.worker.close());
  await fake.worker.sync('synthetic-a',2);await fake.worker.sync('synthetic-b',4);
  assert.equal(fake.worker.diagnostic('synthetic-a').generation,2);
  const login=await fake.worker.login('synthetic-a');
  // An unconfirmed candidate does not discard the old account's query proof.
  assert.equal(fake.worker.diagnostic('synthetic-a').generation,2);
  fake.contexts.at(-1).page.currentUrl=OFFICIAL_ORIGIN+'/personal.html';
  assert.equal((await fake.worker.check(login.challenge_id)).generation,3);
  assert.throws(()=>fake.worker.diagnostic('synthetic-a'),error=>error.kind==='not_available');
  assert.equal(fake.worker.diagnostic('synthetic-b').generation,4);
});

test('shipping diagnostics group only safe shapes without IDs, values, titles, tokens or unknown business messages',()=>{
  const id='SYNTHETIC_PRIVATE_ORDER',number='SYNTHETIC_PRIVATE_WAYBILL';
  const bundle={captured_at:'2026-10-24T01:00:00Z',authenticated:true,complete:false,
    orders:[{order_sn:id,trackingNumber:id,orderStatusPrompt:'交易成功',orderGoods:[{goodsName:'SYNTHETIC_PRIVATE_TITLE'}],accessToken:'SYNTHETIC_PRIVATE_TOKEN',
      SYNTHETIC_PRIVATE_DYNAMIC_NAME:{trackingNumber:number},[number]:{trackingNumber:number}}],
    details:[{order_sn:id,raw:{data:{orderSn:id,expressInfo:{trackingNumber:number,SYNTHETIC_PRIVATE_NESTED_KEY:{trackingNumber:number}},
      orderStatusPrompt:'SYNTHETIC_PRIVATE_BUSINESS_TEXT',session_cookie:'SYNTHETIC_PRIVATE_COOKIE',SYNTHETIC_PRIVATE_NICKNAME:'irrelevant'}}}],shipments:[],
    coverage:{pagination_stop:'explicit_end',detail_stop:'missing_responses',orders_observed:1,private_value:'SYNTHETIC_PRIVATE',details_attempted:false}};
  const result=captureDiagnostic(bundle),text=JSON.stringify(result),row=result.missing_shipping_groups[0];
  assert.equal(text.includes('SYNTHETIC_PRIVATE'),false);assert.equal(text.includes('accessToken'),false);assert.equal(text.includes('session_cookie'),false);
  assert.equal(row.count,1);assert.deepEqual(row.status_terms,['交易成功']);
  assert.equal(row.order_tracking_fields[0].equals_order_id,true);assert.equal(row.detail_tracking_fields[0].equals_order_id,false);
  assert.equal(row.detail_tracking_fields[0].valid_syntax,true);assert.equal(row.detail_tracking_fields[0].path,'expressInfo.trackingNumber');
  assert.equal(row.order_tracking_fields.length,1);assert.equal(row.detail_tracking_fields.length,1);
  assert.equal(row.order_unknown_key_count,3);assert.equal(row.detail_unknown_key_count,2);
  assert.deepEqual(result.coverage,{pagination_stop:'explicit_end',detail_stop:'missing_responses',orders_observed:1});
});

test('diagnostic never traverses unapproved containers or reflects unknown dynamic keys as paths',()=>{
  const id='SYNTHETIC_A',secret='SYNTHETIC_PRIVATE_DYNAMIC_SHIPMENT_KEY';
  const result=captureDiagnostic({orders:[{order_sn:id,shipping:{[secret]:{trackingNumber:secret}},[secret]:{trackingNumber:secret}}],details:[],shipments:[]});
  const row=result.missing_shipping_groups[0];
  assert.equal(JSON.stringify(result).includes(secret),false);assert.deepEqual(row.order_keys,['order_sn','shipping']);
  assert.equal(row.order_unknown_key_count,1);assert.deepEqual(row.order_tracking_fields,[]);
});

test('diagnostic metadata does not classify successful business orders as virtual or erase unknown physical requirements',()=>{
  const make=id=>({order_sn:id,orderStatusPrompt:'交易成功'}),orders=[make('SYNTHETIC_A'),make('SYNTHETIC_B')];
  const result=captureDiagnostic({authenticated:true,complete:false,orders,details:orders.map(order=>({order_sn:order.order_sn,raw:{data:{orderSn:order.order_sn,expressInfo:null}}})),shipments:[]});
  assert.equal(result.complete,false);assert.equal(result.counts.orders_without_shipping,2);
  assert.equal(result.missing_shipping_groups.length,1);assert.equal(result.missing_shipping_groups[0].count,2);
  assert.deepEqual(result.missing_shipping_groups[0].status_terms,['交易成功']);
  assert.equal(JSON.stringify(result).includes('virtual'),false);
});

test('an explicit no-waybill order detail does not require physical shipping merely because it is cancelled or unshipped',async t=>{
  for(const prompt of ['订单已取消','待发货','虚拟商品，无需物流']){
    const fake=setup([saved('synthetic-a',2)]);t.after(()=>fake.worker.close());
    fake.setGoto(async(context,value)=>{
      const url=new URL(value);
      if(url.pathname==='/orders.html')return {orders:[{order_sn:'SYNTHETIC_ORDER',offset:'SYNTHETIC_END',order_status_prompt:prompt}]};
      context.documentData={orderSn:'SYNTHETIC_ORDER',orderGoods:[],expressInfo:null,orderStatusPrompt:prompt};
    });
    fake.setWheel(async context=>context.emit({orders:[]},200,{postData:{type:'all',page:1,size:10,offset:'SYNTHETIC_END'}}));
    const result=await fake.worker.sync('synthetic-a',2);
    assert.equal(result.complete,true);assert.equal(result.details.length,1);assert.equal(result.shipments.length,0);
    assert.deepEqual(result.warnings,[]);
  }
});

function detailEvidenceFixture(){
  const id='SYNTHETIC_BOUND_ORDER',number='SYNTHETIC_BOUND_WAYBILL';
  return {id,number,order:{order_sn:id,tracking_number:number,order_status_prompt:'交易成功'},
    raw:{data:{orderSn:id,trackingNumber:number,expressInfo:{trackingNumber:number,traces:[
      {info:'合成运输中',time:'2026-10-22 10:00:00',status:'SEND'},
      {info:'合成已揽收',timestamp:1792612800000,status:'GOT'},
    ]}}}};
}

test('same explicitly bound single-waybill carrier traces in detail are equivalent evidence when no separate shipping response exists',()=>{
  const {order,raw,id}=detailEvidenceFixture();assert.equal(detailShipmentEvidence(order,raw,id),true);
  assert.equal(detailShipmentEvidence({...order,tracking_number:''},{data:{orderSn:id,trackingNumber:'',orderGoods:[]}},id),false);
  assert.equal(detailShipmentEvidence(order,raw,id,{split:true}),false);
});

test('actual departure nodes qualify but delivery words in business completion do not become physical evidence',()=>{
  for(const info of ['合成快件已发出，下一站合成分拨中心','合成快件离开分拨中心，发往合成站','合成快件装车后运往合成站']){
    const f=detailEvidenceFixture();f.raw.data.expressInfo.traces=[{info,time:'2026-10-22 10:00:00',status:'OTHER'}];
    assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),true);
  }
  for(const info of ['合成交易成功，配送服务结束','合成订单已完成，已发出完成提示']){
    const f=detailEvidenceFixture();f.raw.data.expressInfo.traces=[{info,time:'2026-10-22 10:00:00',status:'SIGNED'}];
    assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),false);
  }
});

test('strictly bound detail traces retain older neutral notices without requiring a logistics keyword on every row',()=>{
  const f=detailEvidenceFixture();f.raw.data.expressInfo.traces=[
    {info:'合成运输中',time:'2026-10-22 10:00:00',status:'SEND'},
    {info:'合成服务提醒，请留意通知',time:'2026-10-22 09:00:00',status:'SYNTHETIC_UNPUBLISHED_STATUS'},
    {info:'合成服务记录',time:'2026-10-22 08:00:00',status:'OTHER'},
    {info:'合成订单处理记录',time:'2026-10-22 07:00:00',status:'PRINT'},
    {info:'合成订单建立记录',time:'2026-10-22 06:00:00',status:'CREATE'},
  ];
  const diagnostic={};assert.equal(detailShipmentEvidence(f.order,f.raw,f.id,{diagnostic}),true);
  const context=diagnostic.contexts.at(-1);assert.equal(context.physical_node_count,1);assert.equal(context.auxiliary_node_count,2);
  assert.equal(JSON.stringify(diagnostic).includes('SYNTHETIC_UNPUBLISHED_STATUS'),false);
  assert.equal(f.raw.data.expressInfo.traces.length,5); // Evidence inspection never rewrites payload nodes.
  f.raw.data.expressInfo.traces[1].time='今天 09:00';
  assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),false);
});

test('unknown latest notices and business-only traces cannot prove completion or conceal a missing cabinet pickup code',()=>{
  const f=detailEvidenceFixture();
  f.raw.data.expressInfo.traces.push({info:'合成服务提醒，请留意通知',time:'2026-10-23 10:00:00',status:'SYNTHETIC_UNPUBLISHED_STATUS'});
  const diagnostic={};assert.equal(detailShipmentEvidence(f.order,f.raw,f.id,{diagnostic}),false);
  assert.equal(diagnostic.contexts.at(-1).reason,'latest_trace_unrecognized');
  f.raw.data.expressInfo.traces.at(-1).status='IN_CABINET';
  assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),false);
  f.raw.data.expressInfo.pick_code='SYNTHETIC-PICKUP';assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),true);
  delete f.raw.data.expressInfo.pick_code;
  f.raw.data.expressInfo.traces=[{info:'合成订单建立记录',time:'2026-10-22 06:00:00',status:'CREATE'},
    {info:'合成交易成功，配送服务结束',time:'2026-10-22 07:00:00',status:'SYNTHETIC_UNPUBLISHED_STATUS'}];
  assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),false);
});

test('actual signature versus station receipt remains distinct when auxiliary carrier notices are present',()=>{
  const f=detailEvidenceFixture();f.raw.data.expressInfo.traces.push(
    {info:'合成服务提醒',time:'2026-10-22 11:00:00',status:'SYNTHETIC_UNPUBLISHED_STATUS'},
    {info:'合成已签收（驿站代收）',time:'2026-10-23 10:00:00',status:'SIGNED'});
  assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),false);
  f.raw.data.expressInfo.traces.at(-1).info='合成包裹已签收';
  assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),true);
  f.raw.data.expressInfo.traces.at(-1).info='合成您的快件已取走【合成驿站】';
  assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),true);
  assert.equal(Object.hasOwn(f.raw.data.expressInfo,'pick_code'),false);
});

test('latest categories expose fixed semantic flags only and never borrow historical cabinet status',()=>{
  const f=detailEvidenceFixture(),secret='SYNTHETIC_PRIVATE_LATEST_DESCRIPTION';
  f.raw.data.expressInfo.traces=[
    {info:'合成已入柜，等待领取',time:'2026-10-21 10:00:00',status:'IN_CABINET'},
    {info:'合成包裹已签收！（凭取件码）'+secret,time:'2026-10-22 10:00:00',status:'SYNTHETIC_PRIVATE_LATEST_STATUS'},
  ];
  let diagnostic={};detailShipmentEvidence(f.order,f.raw,f.id,{diagnostic});
  const context=diagnostic.contexts.at(-1);assert.deepEqual(context.latest_status_codes,[]);
  assert.deepEqual(context.latest_categories,['signature_text','pickup_code_mention']);
  assert.equal(JSON.stringify(diagnostic).includes('SYNTHETIC_PRIVATE'),false);
  f.raw.data.expressInfo.traces.at(-1).info='合成您的快件已取走【合成驿站】';
  diagnostic={};assert.equal(detailShipmentEvidence(f.order,f.raw,f.id,{diagnostic}),true);
  assert.deepEqual(diagnostic.contexts.at(-1).latest_categories,['withdrawal_text','pickup_place_mention']);
  assert.equal(diagnostic.contexts.at(-1).latest_categories.includes('storage_text'),false);
});

test('verified carrier completion and personal withdrawal outrank a historical pickup code mention or station signature name',()=>{
  for(const info of [
    '合成包裹已签收！（凭取件码）如有问题请电联合成客服',
    '合成已由【自提柜】签收','合成【自提柜】包裹已签收，已经妥投',
    '合成驿站已签收','合成签收成功（驿站）','合成签收成功（自提柜）','合成签收成功（合成代收点）',
    '合成快件已送至自提柜，包裹已签收','合成快件已经妥投',
    '合成您的快件已取出签收，签收代收点：合成妈妈驿站',
    '合成您的快件已取走【合成驿站】','合成本人已从驿站取走','合成收件人已从代收点取出',
    '合成客户已领取','合成本人签收','合成快件已取件','合成您已从快递员处取走',
  ]){
    const f=detailEvidenceFixture();f.raw.data.expressInfo.traces=[
      {info:'合成已入柜，等待领取',time:'2026-10-21 10:00:00',status:'IN_CABINET'},
      {info,time:'2026-10-22 10:00:00',status:'SYNTHETIC_UNPUBLISHED_STATUS'},
    ];
    const diagnostic={};assert.equal(transportTextEvidence(info),'collected');
    assert.equal(detailShipmentEvidence(f.order,f.raw,f.id,{diagnostic}),true,info);
    assert.deepEqual(diagnostic.contexts.at(-1).latest_text_states,['collected']);
    assert.equal(Object.hasOwn(f.raw.data.expressInfo,'pick_code'),false);
  }
});

test('proxy signatures, explicit waiting and unfinished recipient collection still cannot qualify without a pickup code',()=>{
  for(const info of ['合成已签收（驿站代收）','合成驿站代签收','合成签收人：前台','合成签收人：合成代收点','合成已由门卫签收','合成已签收，请凭取件码领取',
    '合成快件已签收，暂存代收点','合成已签收，快件已入库','合成已签收，已存放于自提柜',
    '合成快件已投递，收件人凭取件码在【合成驿站】领取',
    '合成尚未取走','合成未本人签收','合成等待本人签收','合成待取件','合成尚未妥投','合成未妥投']){
    const f=detailEvidenceFixture();f.raw.data.expressInfo.traces=[{info,time:'2026-10-22 10:00:00',status:'SYNTHETIC_UNPUBLISHED_STATUS'}];
    assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),false,info);
    assert.notEqual(transportTextEvidence(info),'collected');
  }
  for(const info of ['合成快递员已取走，正在运输','合成快递员已领取快件，正在运输','合成配送员已取出包裹，继续派送']){
    assert.equal(transportTextEvidence(info),'in_transit');
  }
});

test('cabinet and station names alone no longer request a missing pickup code after carrier completion',()=>{
  for(const info of ['合成已由【自提柜】签收','合成【自提柜】包裹已签收，已经妥投',
    '合成驿站已签收','合成签收成功（驿站）','合成签收成功（自提柜）','合成签收成功（合成代收点）']){
    const f=detailEvidenceFixture();f.raw.data.expressInfo.traces=[{info,time:'2026-10-22 10:00:00',status:'IN_CABINET'}];
    const diagnostic={};assert.equal(transportTextEvidence(info),'collected');
    assert.equal(detailShipmentEvidence(f.order,f.raw,f.id,{diagnostic}),true,info);
    assert.equal(diagnostic.contexts.at(-1).reason,'qualified');
    assert.equal(Object.hasOwn(f.raw.data.expressInfo,'pick_code'),false);
  }
});

test('explicit carrier completion survives adjacent order-completion wording but business completion alone does not',()=>{
  for(const info of ['合成订单已完成，包裹签收成功','合成订单已完成，包裹已由自提柜签收','合成交易成功，快件已经妥投']){
    const f=detailEvidenceFixture();f.raw.data.expressInfo.traces=[{info,time:'2026-10-22 10:00:00',status:'SIGNED'}];
    assert.equal(transportTextEvidence(info),'collected',info);assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),true,info);
  }
  for(const info of ['合成订单已完成','合成交易成功，配送服务结束','合成订单已完成，等待签收','合成交易成功，尚未妥投']){
    const f=detailEvidenceFixture();f.raw.data.expressInfo.traces=[{info,time:'2026-10-22 10:00:00',status:'SIGNED'}];
    assert.equal(transportTextEvidence(info),'unknown',info);assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),false,info);
  }
});

test('negated delivery and explicit storage still retain completeness safeguards',()=>{
  for(const info of ['合成尚未妥投','合成未妥投','合成自提柜快件尚未签收']){
    const f=detailEvidenceFixture();f.raw.data.expressInfo.traces=[{info,time:'2026-10-22 10:00:00',status:'SIGNED'}];
    const diagnostic={};assert.equal(detailShipmentEvidence(f.order,f.raw,f.id,{diagnostic}),false,info);
    assert.equal(diagnostic.contexts.at(-1).reason,'latest_receipt_unconfirmed');
  }
  for(const info of ['合成快件已投递至合成代收点，收件人凭码领取','合成交易成功，订单已完成','合成订单已完成，配送服务结束']){
    assert.notEqual(transportTextEvidence(info),'collected',info);
  }
  // An actual carrier node now recognizes an unqualified delivered receipt;
  // the order summary and explicit station pickup remain separate evidence.
  assert.equal(transportTextEvidence('合成快件已投递'),'collected');
  const f=detailEvidenceFixture();f.raw.data.expressInfo.traces=[{info:'合成自提柜已入柜，等待领取',time:'2026-10-22 10:00:00',status:'IN_CABINET'}];
  assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),false);
  f.raw.data.expressInfo.pick_code='SYNTHETIC-PICKUP';assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),true);
});

test('a one-package UI label does not announce a split while an explicit multi-package label still requests its normal response',async t=>{
  for(const [label,shouldSplit]of [['共1个包裹',false],['共2个包裹',true]]){
    const fake=setup([saved('synthetic-a',2)]);t.after(()=>fake.worker.close());const f=detailEvidenceFixture();
    fake.setGoto(async(context,value)=>{
      if(new URL(value).pathname==='/orders.html')return {orders:[{...f.order,offset:'SYNTHETIC_END'}]};
      context.documentData=f.raw.data;context.splitLabel=label;context.splitClickError=new WorkerError('network_error','合成拆包响应中断');
    });
    fake.setWheel(async context=>context.emit({orders:[]},200,{postData:{type:'all',page:1,offset:'SYNTHETIC_END'}}));
    const result=await fake.worker.sync('synthetic-a',2);
    assert.equal(fake.contexts[0].page.events.some(event=>event[0]==='official-split'),shouldSplit);
    assert.equal(result.complete,!shouldSplit);
    if(!shouldSplit)assert.equal(result.warnings.some(warning=>warning.includes('拆包')),false);
  }
});

test('detail evidence rejects wrong order, conflicting/missing tracking, split shipments and malformed actual nodes',()=>{
  const changes=[
    f=>delete f.raw.data.orderSn,
    f=>f.raw.data.orderSn='SYNTHETIC_OTHER_ORDER',
    f=>f.raw.data.expressInfo.orderSn='SYNTHETIC_OTHER_ORDER',
    f=>f.raw.data.expressInfo.trackingNumber='SYNTHETIC_OTHER_WAYBILL',
    f=>f.raw.data.tracking_number='SYNTHETIC_OTHER_WAYBILL',
    f=>f.raw.data.multiExpressInfos=[{trackingNumber:f.number}],
    f=>f.raw.data.expressInfo.traces=[],
    f=>f.raw.data.expressInfo.traces=[{info:'交易成功',status:'SIGNED',time:'2026-10-22 10:00:00'}],
    f=>f.raw.data.expressInfo.traces=[{info:'合成派送中',status:'SEND',time:'今天 10:00'}],
    f=>f.raw.data.expressInfo.traces=[{info:'合成运输中',time:'2026-02-30 10:00:00'}],
    f=>f.raw.data.expressInfo.traces=[{info:'合成运输中',time:'2026-10-22 24:00:00'}],
    f=>f.raw.data.expressInfo.traces=[{info:'合成运输中',orderSn:'SYNTHETIC_OTHER_ORDER',time:'2026-10-22 10:00:00'}],
    f=>f.raw.data.expressInfo.traces=[{info:'合成运输中',trackingNumber:'SYNTHETIC_OTHER_WAYBILL',time:'2026-10-22 10:00:00'}],
  ];
  for(const change of changes){const f=detailEvidenceFixture();change(f);assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),false);}
});

test('cached detail rejection reports only fixed reasons, field types and formats without payload values or unknown keys',()=>{
  const f=detailEvidenceFixture(),secret='SYNTHETIC_PRIVATE_ROW_SECRET';
  f.raw.data.expressInfo.traces=[{info:'合成快件运输中 '+secret,time:'2026/10/22 10:00:00',status:secret,[secret]:{trackingNumber:secret}}];
  const diagnostic={};assert.equal(detailShipmentEvidence(f.order,f.raw,f.id,{diagnostic}),false);
  assert.equal(diagnostic.reason,'detail_evidence_incomplete');
  const nested=diagnostic.contexts.find(context=>context.path==='detail.expressInfo');
  assert.equal(nested.reason,'trace_time_unrecognized');
  assert.deepEqual(nested.traces.time_fields,[{field:'time',types:['string'],formats:['full_datetime_slash'],present_count:1,valid_count:0}]);
  assert.deepEqual(nested.traces.known_keys,['info','status','time']);assert.equal(nested.traces.unknown_key_count,1);
  assert.deepEqual(nested.traces.status_codes,[]);assert.equal(nested.traces.unknown_status_count,1);
  const cache=captureDiagnostic({orders:[f.order],details:[{order_sn:f.id,raw:f.raw}],shipments:[]});
  const text=JSON.stringify(cache);assert.equal(text.includes(secret),false);assert.equal(text.includes(f.id),false);assert.equal(text.includes(f.number),false);
  assert.equal(text.includes('2026/10/22'),false);assert.equal(text.includes('合成快件运输中'),false);
  assert.equal(cache.missing_shipping_groups[0].detail_transport.contexts.at(-1).reason,'trace_time_unrecognized');
});

test('detail rejection distinguishes binding, business-only nodes, missing text and pending code without weakening completion',()=>{
  for(const [change,reason] of [
    [f=>f.raw.data.orderSn='SYNTHETIC_OTHER_ORDER','detail_binding'],
    [f=>f.raw.data.expressInfo.traces=[{info:'交易成功',time:'2026-10-22 10:00:00',status:'SIGNED'}],'no_physical_nodes'],
    [f=>f.raw.data.expressInfo.traces=[{time:'2026-10-22 10:00:00'}],'missing_trace_text'],
    [f=>f.raw.data.expressInfo.traces=[{info:'合成已入柜，等待领取',time:'2026-10-22 10:00:00',status:'IN_CABINET'}],'pending_without_code'],
  ]){
    const f=detailEvidenceFixture();change(f);const diagnostic={};assert.equal(detailShipmentEvidence(f.order,f.raw,f.id,{diagnostic}),false);
    assert.equal(diagnostic.reason===reason||diagnostic.contexts.some(context=>context.reason===reason),true);
  }
});

test('pending cabinet detail without a code still requires the shipping page while actual signed or moving nodes do not invent a code',()=>{
  const f=detailEvidenceFixture();f.raw.data.expressInfo.traces=[{info:'合成已入柜，等待领取',status:'IN_CABINET',time:'2026-10-22 10:00:00'}];
  assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),false);
  f.raw.data.expressInfo.pick_code='SYNTHETIC-PICKUP';assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),true);
  delete f.raw.data.expressInfo.pick_code;
  f.raw.data.expressInfo.traces.push({info:'合成包裹已签收',status:'SIGNED',time:'2026-10-23 10:00:00'});
  assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),true);
  assert.equal(Object.hasOwn(f.raw.data.expressInfo,'pick_code'),false);
});

test('ordinary completed pagination with two no-waybill orders and a detail-only physical trace can finish without fabricating shipments',async t=>{
  const fake=setup([saved('synthetic-a',2)]);t.after(()=>fake.worker.close());const f=detailEvidenceFixture();
  const orders=[f.order,{order_sn:'SYNTHETIC_NO_TRACK_A',offset:'A',order_status_prompt:'交易成功'},
    {order_sn:'SYNTHETIC_NO_TRACK_B',offset:'B',order_status_prompt:'交易成功'}];
  fake.setGoto(async(context,value)=>{
    const url=new URL(value);if(url.pathname==='/orders.html')return {orders};
    const id=url.searchParams.get('order_sn');context.documentData=id===f.id?f.raw.data:{orderSn:id,trackingNumber:'',orderGoods:[],orderStatusPrompt:'交易成功'};
  });
  fake.setWheel(async context=>context.emit({orders:[]},200,{postData:{type:'all',page:1,size:10,offset:'B'}}));
  const result=await fake.worker.sync('synthetic-a',2);
  assert.equal(result.complete,true);assert.equal(result.details.length,3);assert.deepEqual(result.shipments,[]);
  assert.equal(result.coverage.detail_shipping_equivalent_orders,1);assert.equal(result.coverage.pagination_stop,'explicit_end');
  assert.equal(result.coverage.shipping_unconfirmed_orders,0);
  assert.deepEqual(result.warnings,[]);assert.equal(fake.records.get('synthetic-a').generation,2);
  const diagnostic=fake.worker.diagnostic('synthetic-a');
  assert.equal(diagnostic.missing_shipping_groups.filter(group=>group.detail_transport_evidence).reduce((count,group)=>count+group.count,0),1);
  assert.equal(JSON.stringify(diagnostic).includes(f.number),false);
});

test('explicit storage action and a transit centre arrival keep distinct physical semantics',()=>{
  for(const text of ['合成已签收，放在快递柜','合成已签收，存放在合成驿站'])assert.equal(transportTextEvidence(text),'pending');
  for(const text of ['合成包裹到达分拣中心','合成快件到达转运中心'])assert.equal(transportTextEvidence(text),'in_transit');
  assert.equal(transportTextEvidence('合成快件已取件','courier_collection'),'in_transit');
  assert.equal(transportTextEvidence('合成本人已取件','courier_collection'),'collected');
});

test('unmatched lifecycle history cannot finish or invalidate a current bound transport timeline',()=>{
  const f=detailEvidenceFixture();
  f.raw.data.expressInfo.traces=[
    {info:'合成柜机已入柜，等待领取',time:'2026-10-22 10:00:00',status:'IN_CABINET'},
    {info:'合成本人已从柜机取走',time:'2026-10-23 10:00:00',status:'SIGNED',state_scope:'unmatched_lifecycle'},
  ];
  assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),false);
  f.raw.data.expressInfo.pick_code='SYNTHETIC-CURRENT';
  assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),true);
  f.raw.data.expressInfo.traces[1].time='今天 10:00';
  assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),true);
});

test('delivery completion text distinguishes the recipient from transit hubs and pickup storage',()=>{
  const cases=[
    ['合成：您的快件已送达。','collected'],['合成：快件已经送达收件人。','collected'],
    ['合成：您的包裹配送完成。','collected'],['合成：快件配送已完成。','collected'],['合成：已完成配送。','collected'],
    ['合成：您的快件已派送成功。','collected'],['合成：快件派送成功。','collected'],['合成：您的快件已投递。','collected'],
    ['合成：您的快件已派送至本人。','collected'],['合成：您的快件已派送至收件人。','collected'],
    ['合成：已派送至本人，如有问题联系派件员，取件服务电话见平台。','collected'],
    ['合成：快件已送达合成配送站。','in_transit'],['合成：已送达合成分拣中心。','in_transit'],
    ['合成：已送达合成网点暂存，等待转运。','in_transit'],
    ['合成：快件已到达合成配送站。','in_transit'],['合成：配送完成，已到达合成配送站。','in_transit'],
    ['合成：快件到达合成配送中心。','in_transit'],['合成：已到达合成分拣中心。','in_transit'],
    ['合成：已送达合成快递营业厅。','in_transit'],
    ['合成：已投递至合成配送站。','in_transit'],['合成：派送成功至合成网点。','in_transit'],['合成：已派送至合成分拣中心。','in_transit'],
    ['合成：已送达合成驿站，收件人凭取件码领取。','pending'],
    ['合成：配送完成，快件暂存快递柜等待领取。','pending'],
    ['合成：已送达合成服务点，请自提。','pending'],['合成：配送完成，请自取。','pending'],['合成：配送完成，等待自提。','pending'],
    ['合成：已投递至合成代收点，收件人凭取件码领取。','pending'],['合成：已投递至合成柜机，收件人凭码领取。','pending'],
    ['合成：派送成功，收件人凭码在合成驿站领取。','pending'],['合成：已派送成功至合成驿站。','pending'],
    ['合成：已派送至本人，快件暂存柜机等待领取。','pending'],
    ['合成：尚未送达。','unknown'],['合成：未能送达，稍后重派。','unknown'],
    ['合成：预计明日送达。','unknown'],['合成：预计明天配送完成。','unknown'],
    ['合成：尚未投递。','unknown'],['合成：未能投递。','unknown'],['合成：预计投递成功。','unknown'],['合成：派送未成功。','unknown'],
    ['合成：尚未派送至本人。','unknown'],['合成：未派送成功。','unknown'],
    ['合成：配送未完成。','unknown'],['合成：配送尚未完成。','unknown'],['合成：配送失败。','exception'],
    ['合成：派送失败。','exception'],['合成：投递失败。','exception'],['合成：快件已派送。','in_transit'],
    ['合成：正在配送。','in_transit'],['合成：正在派送，请准备签收。','in_transit'],
    ['合成：订单已完成。','unknown'],['合成：交易成功，配送服务结束。','unknown'],
  ];
  for(const [text,status] of cases)assert.equal(transportTextEvidence(text),status,text);
  assert.equal(transportTextEvidence('DELIVERED'),'unknown');
});

test('source delivery labels qualify only a bound physical trace and never bypass pending code or negative delivery',()=>{
  for(const label of ['已送达','配送完成','已派送成功','已投递','已派送至本人','DELIVERED']){
    const f=detailEvidenceFixture();f.raw.data.expressInfo.traces=[{info:'合成：服务结果已更新。',time:'2026-10-22 10:00:00',status_name:label}];
    assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),true,label);
    assert.equal(detailShipmentEvidence(f.order,{...f.raw,data:{...f.raw.data,trackingNumber:'',expressInfo:{...f.raw.data.expressInfo,trackingNumber:''}}},f.id),false);
  }
  for(const info of ['合成：尚未送达。','合成：预计明天配送完成。','合成：配送未完成。','合成：订单已完成。']){
    const f=detailEvidenceFixture();f.raw.data.expressInfo.traces=[{info,time:'2026-10-22 10:00:00',status:'DELIVERED'}];
    assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),false,info);
  }
  const f=detailEvidenceFixture();f.raw.data.expressInfo.traces=[{info:'合成：已送达合成驿站，收件人凭取件码领取。',time:'2026-10-22 10:00:00',status:'DELIVERED'}];
  assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),false);
  f.raw.data.expressInfo.pick_code='SYNTHETIC_PICKUP';assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),true);
});

test('agreed actual doorstep placement is a carrier receipt while consent and unfinished-placement negatives remain unconfirmed',()=>{
  for(const text of ['合成：【客户同意】快件已放在（家门口），如需查找请联系平台。',
    '合成：经收件人同意，快件已放在您的家门口。','合成：客户已同意，快件已放在合成B座二层门口。']){
    assert.equal(transportTextEvidence(text),'collected');
    const f=detailEvidenceFixture();f.raw.data.expressInfo.traces=[{info:text,time:'2026-10-22 10:00:00',status:'OTHER'}];
    assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),true);
  }
  for(const text of ['合成：客户未同意，快件已放在家门口。','合成：未经客户同意，快件已放在家门口。',
    '合成：客户同意吗？快件已放在家门口。','合成：客户同意，准备放在家门口。','合成：客户同意，正在放在家门口。']){
    assert.equal(transportTextEvidence(text),'unknown');
    const f=detailEvidenceFixture();f.raw.data.expressInfo.traces=[{info:text,time:'2026-10-22 10:00:00',status:'DELIVERED'}];
    assert.equal(detailShipmentEvidence(f.order,f.raw,f.id),false);
  }
  assert.equal(transportTextEvidence('合成：客户同意，快件已放在快递柜门口暂存。'),'pending');
  assert.equal(transportTextEvidence('合成：客户同意，快件已放在合成中转站门口。'),'unknown');
  assert.equal(transportTextEvidence('合成：本人已从家门口取走。'),'collected');
});
