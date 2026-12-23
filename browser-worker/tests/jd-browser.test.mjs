import test from 'node:test';
import assert from 'node:assert/strict';
import { deflateSync } from 'node:zlib';
import { runInNewContext } from 'node:vm';
import { JDAuthManager, JD_LOGIN_URL, JD_SESSION_URL, JD_VIEWPORT, jdNavigation, jdCookieCredentials, authenticatedSession, jdQrState, pngDimensions } from '../jd-browser.mjs';
import { createServer } from '../server.mjs';

// Synthetic Playwright/RPC surfaces only; never loads a real page or session.
function png(width=147,height=width){
  function chunk(type,data){
    const name=Buffer.from(type),body=Buffer.concat([name,data]);let crc=0xffffffff;
    for(const byte of body){crc^=byte;for(let bit=0;bit<8;bit++)crc=(crc>>>1)^((crc&1)?0xedb88320:0);}
    const size=Buffer.alloc(4),check=Buffer.alloc(4);size.writeUInt32BE(data.length);check.writeUInt32BE((crc^0xffffffff)>>>0);
    return Buffer.concat([size,body,check]);
  }
  const header=Buffer.alloc(13);header.writeUInt32BE(width,0);header.writeUInt32BE(height,4);header[8]=8;
  return Buffer.concat([Buffer.from([137,80,78,71,13,10,26,10]),chunk('IHDR',header),chunk('IDAT',deflateSync(Buffer.alloc((width+1)*height))),chunk('IEND',Buffer.alloc(0))]);
}
const officialQr=()=>({present:true,src:'https://qr.m.jd.com/show?SYNTHETIC_ONLY=1',visible:true,complete:true,width:147,height:147,failed:false,verification_required:false});
const cookie=(value='SYNTHETIC_THOR',extra={})=>({name:'thor',value,domain:'.jd.com',path:'/',expires:-1,...extra});
function setup(options={}){
  let now=1000,browserClosed=0;const contexts=[];
  const browser={async close(){browserClosed++;},async newContext(metadata){
    const context={metadata,closed:false,jar:[],qr:officialQr(),auth:false,probeStatus:200,probeBody:null,probes:[],events:[],async route(pattern,handler){this.routePattern=pattern;this.routeHandler=handler;},on(){},async close(){this.closed=true;},async cookies(){return structuredClone(this.jar);},request:{async get(url,opts){context.probes.push({url,opts});return {status:()=>context.probeStatus,body:async()=>Buffer.from(context.probeBody??('familyParcelJdAuth('+JSON.stringify({Identity:{IsAuthenticated:context.auth}})+');'))};}},async newPage(){return page;}};
    const page={currentUrl:'about:blank',closed:false,setDefaultTimeout(){},setDefaultNavigationTimeout(){},url(){return this.currentUrl;},isClosed(){return this.closed;},async goto(url){this.currentUrl=url;if(context.gotoError)throw new Error('SYNTHETIC_PRIVATE_GOTO');},async setContent(html){context.serviceFrame=html;},async screenshot(){return context.framePng??png(JD_VIEWPORT.width,JD_VIEWPORT.height);},async evaluate(){return structuredClone(context.qr);},locator(selector){assert.equal(selector,'#passport-main-qrcode-img');return {async screenshot(){if(context.onQrShot)context.onQrShot();return context.qrPng??png();}};},mouse:{async click(x,y){context.events.push(['click',x,y]);},async move(x,y){context.events.push(['move',x,y]);},async down(){context.events.push(['down']);},async up(){context.events.push(['up']);}},keyboard:{async insertText(text){context.events.push(['type',text]);},async press(key){context.events.push(['key',key]);}}};
    context.page=page;contexts.push(context);return context;
  }};
  const manager=new JDAuthManager({engine:async()=>browser,clock:()=>now,qrWait:0,startCooldown:0,probeInterval:0,...options});
  return {manager,contexts,browser,get now(){return now;},advance(ms){now+=ms;},browserClosed:()=>browserClosed};
}
async function confirmed(fake,id='synthetic-account'){
  const login=await fake.manager.start(id),context=fake.contexts.at(-1);
  context.jar=[cookie('SYNTHETIC_'+id)];context.auth=true;
  return {login,context,result:await fake.manager.poll(login.challenge_id)};
}

test('two local JD accounts get isolated fresh contexts and never close the shared PDD engine',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());
  const a=await fake.manager.start('synthetic-a'),b=await fake.manager.start('synthetic-b');
  assert.notEqual(a.challenge_id,b.challenge_id);assert.equal(fake.contexts.length,2);
  fake.contexts[0].jar=[cookie('SYNTHETIC_A')];fake.contexts[0].auth=true;
  assert.equal((await fake.manager.poll(a.challenge_id)).credentials.cookie,'thor=SYNTHETIC_A');
  assert.equal((await fake.manager.poll(b.challenge_id)).status,'pending');
  for(const context of fake.contexts){assert.deepEqual(context.metadata.viewport,JD_VIEWPORT);assert.equal(Object.hasOwn(context.metadata,'storageState'),false);assert.equal(Object.hasOwn(context.metadata,'userAgent'),false);assert.equal(context.page.currentUrl,JD_LOGIN_URL);}
  await fake.manager.close();assert.equal(fake.browserClosed(),0);assert(fake.contexts.every(context=>context.closed));
});
test('opening a replacement closes only that account candidate and keeps another candidate',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const a=await fake.manager.start('synthetic-a'),b=await fake.manager.start('synthetic-b');
  await fake.manager.start('synthetic-a');assert.equal(fake.contexts[0].closed,true);assert.equal(fake.contexts[1].closed,false);
  await assert.rejects(()=>fake.manager.poll(a.challenge_id),error=>error.kind==='expired'&&error.status===410);
  assert.equal((await fake.manager.poll(b.challenge_id)).status,'pending');
});
test('manager limits concurrent contexts and same-account start rate without silently evicting another login',async t=>{
  const fake=setup({maxContexts:1,startCooldown:10000});t.after(()=>fake.manager.close());
  const first=await fake.manager.start('synthetic-a');
  await assert.rejects(()=>fake.manager.start('synthetic-b'),error=>error.kind==='busy');
  await assert.rejects(()=>fake.manager.start('synthetic-a'),error=>error.kind==='rate_limited');
  assert.equal(fake.contexts.length,1);assert.equal((await fake.manager.poll(first.challenge_id)).status,'pending');
});
test('concurrent starts across accounts cannot race beyond the global context limit',async t=>{
  const fake=setup({maxContexts:2});t.after(()=>fake.manager.close());
  const results=await Promise.allSettled(['synthetic-a','synthetic-b','synthetic-c','synthetic-d'].map(id=>fake.manager.start(id)));
  assert.equal(results.filter(result=>result.status==='fulfilled').length,2);
  assert.equal(results.filter(result=>result.status==='rejected'&&result.reason.kind==='busy').length,2);
  assert.equal(fake.contexts.length,2);assert.equal([...fake.manager.challenges.values()].filter(value=>!value.closed).length,2);
});
test('thor alone, login DOM and malformed authentication values are never confirmation',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-a'),context=fake.contexts[0];
  assert.equal((await fake.manager.poll(login.challenge_id)).status,'pending');assert.equal(context.probes.length,0);
  context.jar=[cookie()];assert.equal((await fake.manager.poll(login.challenge_id)).status,'pending');
  assert.equal(context.probes[0].url,JD_SESSION_URL);assert.equal(context.probes[0].opts.maxRedirects,0);
  context.probeBody='familyParcelJdAuth({"Identity":{"IsAuthenticated":"true"}})';
  await assert.rejects(()=>fake.manager.poll(login.challenge_id),error=>error.kind==='schema');
  assert.equal(fake.manager.challenges.get(login.challenge_id).delivery,null);
});
test('verified credential delivery is private, stable until ACK, then closed and replay-safe',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const {login,context,result}=await confirmed(fake);
  assert.equal(result.status,'confirmed');assert.equal(result.account_id,'synthetic-account');assert.match(result.export_id,/^[0-9a-f]{48}$/);
  assert.equal(await fake.manager.challenges.get(login.challenge_id).queue,undefined);
  assert.deepEqual(result.credentials,{cookie:'thor=SYNTHETIC_synthetic-account',query_mode:'pc'});assert.equal(context.closed,false);
  context.jar=[cookie('SYNTHETIC_CHANGED_AFTER_DELIVERY')];assert.deepEqual(await fake.manager.poll(login.challenge_id),result);
  await assert.rejects(()=>fake.manager.ack(login.challenge_id,'0'.repeat(48)),error=>error.kind==='invalid_input');assert.equal(context.closed,false);
  assert.deepEqual(await fake.manager.ack(login.challenge_id,result.export_id),{ok:true,status:'closed'});assert.equal(context.closed,true);
  assert.equal(fake.manager.challenges.get(login.challenge_id).delivery,null);
  assert.deepEqual(await fake.manager.ack(login.challenge_id,result.export_id),{ok:true,status:'closed'});
  for(const operation of [()=>fake.manager.poll(login.challenge_id),()=>fake.manager.frame(login.challenge_id),()=>fake.manager.qr(login.challenge_id),()=>fake.manager.input(login.challenge_id,{kind:'click',x:1,y:2})])await assert.rejects(operation,error=>error.kind==='expired'&&error.status===410);
  assert.equal(fake.contexts.length,1);assert.equal(fake.browserClosed(),0);
});
test('an export from another candidate cannot ACK or overwrite this candidate',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const a=await confirmed(fake,'synthetic-a'),b=await confirmed(fake,'synthetic-b');
  await assert.rejects(()=>fake.manager.ack(a.login.challenge_id,b.result.export_id),error=>error.kind==='invalid_input');
  assert.equal(a.context.closed,false);assert.equal(b.context.closed,false);assert.deepEqual(await fake.manager.poll(a.login.challenge_id),a.result);
});
test('expiry and browser-side close do not reopen contexts or export stale credentials',async t=>{
  const fake=setup({ttl:100});t.after(()=>fake.manager.close());const first=await fake.manager.start('synthetic-a');fake.advance(101);
  await assert.rejects(()=>fake.manager.poll(first.challenge_id),error=>error.kind==='expired');assert.equal(fake.contexts[0].closed,true);
  const second=await fake.manager.start('synthetic-a');fake.contexts[1].page.closed=true;
  await assert.rejects(()=>fake.manager.frame(second.challenge_id),error=>error.kind==='expired');assert.equal(fake.contexts.length,2);
  await fake.manager.close();await assert.rejects(()=>fake.manager.start('synthetic-b'),error=>error.kind==='expired');
});
test('official placeholders, wrong domains, failed overlays and malformed dimensions never export a QR',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-a'),context=fake.contexts[0];
  for(const change of [{src:'https://img13.360buyimg.com/imagetools/SYNTHETIC_PLACEHOLDER.png'},{src:'https://qr.m.jd.com.evil.invalid/show'},{src:'http://qr.m.jd.com/show'},{failed:true},{complete:false},{visible:false},{height:146}]){
    context.qr={...officialQr(),...change};await assert.rejects(()=>fake.manager.qr(login.challenge_id),error=>error.kind==='qr_not_ready');
    assert.notEqual((await fake.manager.poll(login.challenge_id)).qr_status,'ready');
  }
  context.qr=officialQr();assert.deepEqual(await fake.manager.qr(login.challenge_id),png());
  assert.deepEqual(await fake.manager.frame(login.challenge_id),png(JD_VIEWPORT.width,JD_VIEWPORT.height));
});
test('a QR refreshed during its screenshot is not handed out as a stable code',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-a'),context=fake.contexts[0];
  context.onQrShot=()=>{context.qr.src='https://qr.m.jd.com/show?SYNTHETIC_ONLY=2';};
  await assert.rejects(()=>fake.manager.qr(login.challenge_id),error=>error.kind==='qr_not_ready');
  context.onQrShot=null;context.qrPng=Buffer.from('<html>not PNG</html>');await assert.rejects(()=>fake.manager.qr(login.challenge_id),error=>error.kind==='qr_not_ready');
  context.framePng=png(10,10);await assert.rejects(()=>fake.manager.frame(login.challenge_id),error=>error.kind==='schema');
});
test('manual verification and rate responses remain explicit without solving or exporting cookies',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-a'),context=fake.contexts[0];context.jar=[cookie()];
  context.qr.verification_required=true;assert.equal((await fake.manager.poll(login.challenge_id)).status,'verification_required');assert.equal(context.probes.length,0);
  context.qr.verification_required=false;context.probeStatus=403;assert.equal((await fake.manager.poll(login.challenge_id)).status,'verification_required');
  context.probeStatus=429;await assert.rejects(()=>fake.manager.poll(login.challenge_id),error=>error.kind==='rate_limited');assert.equal(fake.manager.challenges.get(login.challenge_id).delivery,null);assert.equal(context.closed,false);
});
test('normal input is bounded and confirmed/foreign pages cannot accept more input',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-a'),context=fake.contexts[0];
  await fake.manager.input(login.challenge_id,{kind:'click',x:10,y:20});await fake.manager.input(login.challenge_id,{kind:'type',text:'SYNTHETIC_MANUAL_INPUT'});
  await fake.manager.input(login.challenge_id,{kind:'key',key:'Enter'});assert.deepEqual(context.events.slice(0,3),[['click',10,20],['type','SYNTHETIC_MANUAL_INPUT'],['key','Enter']]);
  for(const input of [{kind:'click',x:1280,y:0},{kind:'type',text:'x'.repeat(257)},{kind:'key',key:'F12'},{kind:'click',x:1,y:1,url:'https://evil.invalid'}])await assert.rejects(()=>fake.manager.input(login.challenge_id,input),error=>error.kind==='invalid_input');
  context.page.currentUrl='https://evil.invalid/login';await assert.rejects(()=>fake.manager.input(login.challenge_id,{kind:'click',x:1,y:1}),error=>error.kind==='navigation_blocked');
  assert.equal((await fake.manager.poll(login.challenge_id)).status,'pending');
});
test('navigation and PNG helpers reject foreign/malformed destinations and buffers',()=>{
  for(const url of ['http://passport.jd.com/new/login.aspx','https://passport.jd.com.evil.invalid/new/login.aspx','https://user@passport.jd.com/new/login.aspx','https://passport.jd.com:444/new/login.aspx','https://order.jd.com/cancel.action','https://passport.jd.com/uc/logout'])assert.equal(jdNavigation(url),false);
  for(const url of [JD_LOGIN_URL,'https://passport.jd.com/uc/qrCodeTicketValidation','https://safe.jd.com/SYNTHETIC','https://www.jd.com/','https://www.jd.com/index.html','https://order.jd.com/center/list.action','https://sso.jd.com/setCookie','https://sso.jd.com/popup/redirect','https://passport.jd.com/relay/loginRelay.htm','https://passport.jd.com/user/login/confirm'])assert.equal(jdNavigation(url),true);
  for(const url of ['https://sso.jd.com/pay','https://cashier.jd.com/','https://www.jd.com/order/cancel','https://sso.jd.com.evil.invalid/setCookie'])assert.equal(jdNavigation(url),false);
  assert.equal(pngDimensions(Buffer.alloc(30)),null);assert.equal(pngDimensions(png(50),{qr:true}),null);assert.deepEqual(pngDimensions(png()),{width:147,height:147});
});
test('cookie export rejects collisions and unsafe headers, ignores foreign and host-only state',()=>{
  const result=jdCookieCredentials([cookie(),cookie('FOREIGN',{domain:'.evil.invalid',name:'other'}),cookie('HOST_ONLY',{domain:'passport.jd.com',name:'local'}),cookie('EXPIRED',{name:'retired',expires:0})]);
  assert.deepEqual(result,{cookie:'thor=SYNTHETIC_THOR',query_mode:'pc'});
  for(const cookies of [[cookie(),cookie('OTHER')],[cookie('bad\r\nheader')],[cookie('bad;value')],[cookie('value',{name:'bad name'})],[cookie('value',{name:'x'.repeat(101)})],[cookie('x'.repeat(16385))],[],[cookie('HOST_ONLY',{domain:'passport.jd.com'})]])assert.throws(()=>jdCookieCredentials(cookies));
});
test('session proof is a strict official authentication boolean, never just a cookie or nickname',()=>{
  assert.equal(authenticatedSession('familyParcelJdAuth({"Identity":{"IsAuthenticated":true}});'),true);
  assert.equal(authenticatedSession('{"Identity":{"IsAuthenticated":false}}'),false);
  for(const raw of ['otherCallback({"Identity":{"IsAuthenticated":true}})','{"Identity":{"IsAuthenticated":"true"}}','{"thor":"SYNTHETIC","nickname":"SYNTHETIC"}','<html>verification</html>'])assert.throws(()=>authenticatedSession(raw));
});
test('QR state derives only from actual loaded official DOM image, not a synthetic generation endpoint',()=>{
  assert.equal(jdQrState(officialQr()).qr_status,'ready');assert.equal(jdQrState({...officialQr(),src:'https://img13.360buyimg.com/SYNTHETIC.png'}).qr_status,'loading');
  assert.equal(jdQrState({...officialQr(),failed:true}).qr_status,'failed');assert.equal(jdQrState(null).qr_status,'unavailable');
});

async function route(context,url,{top=true}={}){
  const result={action:null};
  await context.routeHandler({request:()=>({url:()=>url,isNavigationRequest:()=>top,frame:()=>({parentFrame:()=>null})}),async continue(){result.action='continue';},async abort(){result.action='abort';},async fulfill(value){result.action='fulfill';result.response=value;}});
  return result;
}
test('normal official SSO and home destinations do not masquerade as captcha, and HTTP home upgrades locally',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-a'),context=fake.contexts[0];
  assert.equal(new URL(JD_LOGIN_URL).searchParams.get('ReturnUrl'),'https://order.jd.com/center/list.action');
  for(const url of ['https://www.jd.com/index.html','https://sso.jd.com/popup/redirect','https://passport.jd.com/relay/loginRelay.htm']){
    assert.equal((await route(context,url)).action,'continue');context.page.currentUrl=url;
    const value=await fake.manager.poll(login.challenge_id);assert.equal(value.status,'pending');assert.equal(value.phase,'verifying');
  }
  const upgraded=await route(context,'http://www.jd.com/?SYNTHETIC_ONLY=1');
  assert.equal(upgraded.action,'fulfill');assert.equal(upgraded.response.status,307);assert.equal(upgraded.response.headers.location,'https://www.jd.com/?SYNTHETIC_ONLY=1');
  for(const url of ['http://passport.jd.com/uc/login','http://www.jd.com/cart','https://cashier.jd.com/pay'])assert.equal((await route(context,url)).action,'abort');
});
test('only known HTTP auth relays upgrade locally to HTTPS without a plaintext request',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());await fake.manager.start('synthetic-relay');const context=fake.contexts[0];
  for(const value of ['http://passport.jd.com/relay/loginRelay','http://passport.jd.com/relay/loginRelay.htm','http://sso.jd.com/setCookie','http://sso.jd.com/popup/redirect']){
    const result=await route(context,value+'?ticket=SYNTHETIC_PRIVATE#fragment');
    assert.equal(result.action,'fulfill');assert.equal(result.response.status,307);assert.equal(result.response.headers['cache-control'],'no-store');
    assert.equal(result.response.headers.location,value.replace(/^http:/,'https:')+'?ticket=SYNTHETIC_PRIVATE');
    assert.equal(jdNavigation(result.response.headers.location),true);assert.equal((await route(context,result.response.headers.location)).action,'continue');
  }
  for(const value of ['http://passport.jd.com/uc/login','http://passport.jd.com/relay/SYNTHETIC_OTHER','http://passport.jd.com/relay/loginRelay/evil','http://passport.jd.com.evil.invalid/relay/loginRelay','http://sso.jd.com.evil.invalid/setCookie','http://name:secret@passport.jd.com/relay/loginRelay','http://passport.jd.com:8080/relay/loginRelay','http://sso.jd.com:443/setCookie','http://sso.jd.com/pay','http://passport.jd.com/uc/logout','http://sso.jd.com/signout','http://order.jd.com/cancel.action'])assert.equal((await route(context,value)).action,'abort');
  assert.equal(context.probes.length,0);assert.equal(context.events.length,0);
});
test('our blocked navigation remains pending with query-free private diagnostics and a visible service-owned frame',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-a'),context=fake.contexts[0];
  assert.equal((await route(context,'https://unknown-auth.jd.com/SYNTHETIC_UNKNOWN?ticket=SYNTHETIC_SECRET#fragment')).action,'abort');
  context.page.currentUrl='chrome-error://chromewebdata/';
  const value=await fake.manager.poll(login.challenge_id);assert.equal(value.status,'pending');assert.equal(value.phase,'verifying');
  assert.deepEqual(value.navigation,{host:'unknown-auth.jd.com',path:'/SYNTHETIC_UNKNOWN',reason:'blocked_navigation',protocol:'https:',has_userinfo:false,port:''});
  assert.equal(JSON.stringify(value).includes('SYNTHETIC_SECRET'),false);assert.equal(context.probes.length,0);
  assert.deepEqual(await fake.manager.frame(login.challenge_id),png(JD_VIEWPORT.width,JD_VIEWPORT.height));
  assert.match(context.serviceFrame,/本服务提示/);assert.equal(context.serviceFrame.includes('SYNTHETIC_SECRET'),false);
  assert.equal((await fake.manager.poll(login.challenge_id)).status,'pending');
});
test('an issued root session can be strictly verified after our navigation abort without accepting cookies as proof',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-a'),context=fake.contexts[0];
  await route(context,'https://www.jd.com/SYNTHETIC_UNRECOGNISED?ticket=SYNTHETIC_SECRET');context.page.currentUrl='chrome-error://chromewebdata/';
  context.jar=[cookie()];assert.equal((await fake.manager.poll(login.challenge_id)).status,'pending');
  context.auth=true;const value=await fake.manager.poll(login.challenge_id);assert.equal(value.status,'confirmed');assert.equal(value.credentials.cookie,'thor=SYNTHETIC_THOR');
  assert(context.probes.every(probe=>probe.url===JD_SESSION_URL));assert.equal(Object.hasOwn(value,'navigation'),false);
});
test('official risk pages and actual visible captcha never export even an otherwise authenticated candidate',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-a'),context=fake.contexts[0];context.jar=[cookie()];context.auth=true;
  context.page.currentUrl='https://safe.jd.com/SYNTHETIC_MANUAL?ticket=SYNTHETIC_SECRET';
  let value=await fake.manager.poll(login.challenge_id);assert.equal(value.status,'verification_required');assert.equal(value.phase,'verification_required');assert.equal(context.probes.length,0);
  await fake.manager.frame(login.challenge_id);assert.equal(context.serviceFrame,undefined);
  context.page.currentUrl=JD_LOGIN_URL;context.qr.verification_required=true;
  value=await fake.manager.poll(login.challenge_id);assert.equal(value.status,'verification_required');assert.equal(context.probes.length,0);assert.equal(fake.manager.challenges.get(login.challenge_id).delivery,null);
});
test('official AQ verification is shown to the person without probing or delivery, then the same candidate may complete after leaving it',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-aq'),context=fake.contexts[0];context.jar=[cookie()];context.auth=true;
  const url='https://aq.jd.com/certified/index?ticket=SYNTHETIC_PRIVATE';assert.equal(jdNavigation(url),true);assert.equal((await route(context,url)).action,'continue');context.page.currentUrl=url;
  const snapshot=await fake.manager.snapshot(fake.manager.challenges.get(login.challenge_id));assert.equal(snapshot.verification_required,true);assert.equal(snapshot.phase,'verification_required');
  const value=await fake.manager.poll(login.challenge_id);assert.equal(value.status,'verification_required');assert.equal(value.phase,'verification_required');assert.equal(value.qr_status,'unavailable');assert.equal(context.probes.length,0);assert.equal(fake.manager.challenges.get(login.challenge_id).delivery,null);
  await fake.manager.frame(login.challenge_id);assert.equal(context.serviceFrame,undefined);assert.equal(context.closed,false);
  await assert.rejects(()=>fake.manager.qr(login.challenge_id),error=>error.kind==='qr_not_ready');
  for(const unsafe of ['http://aq.jd.com/certified/index','https://aq.jd.com.evil.invalid/certified/index','https://evil-aq.jd.com/certified/index','https://name:secret@aq.jd.com/certified/index','https://aq.jd.com:444/certified/index']){assert.equal(jdNavigation(unsafe),false);assert.equal((await route(context,unsafe)).action,'abort');}
  context.page.currentUrl='https://order.jd.com/center/list.action';await route(context,context.page.currentUrl);const completed=await fake.manager.poll(login.challenge_id);
  assert.equal(completed.status,'confirmed');assert.equal(context.probes.length,1);assert.equal(context.probes[0].url,JD_SESSION_URL);assert.equal(fake.contexts.length,1);
});
test('an AQ verification page appearing while official session proof is in flight still prevents delivery',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-aq-late'),context=fake.contexts[0];context.jar=[cookie()];context.auth=true;
  const get=context.request.get;context.request.get=async(...args)=>{const result=await get(...args);context.page.currentUrl='https://aq.jd.com/certified/index';return result;};
  assert.equal((await fake.manager.poll(login.challenge_id)).status,'verification_required');assert.equal(context.probes.length,1);assert.equal(fake.manager.challenges.get(login.challenge_id).delivery,null);
});
test('a visible official AQ iframe is recognized as human verification rather than a login success',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-aq-frame'),context=fake.contexts[0];context.jar=[cookie()];context.auth=true;
  let frameSrc='https://aq.jd.com/certified/index?ticket=SYNTHETIC_PRIVATE';
  context.page.evaluate=async fn=>runInNewContext('('+fn.toString()+')()',{
    URL,location:{href:JD_LOGIN_URL},getComputedStyle:()=>({display:'block',visibility:'visible',opacity:'1'}),
    document:{body:{innerText:''},querySelector:()=>null,querySelectorAll:()=>[{src:frameSrc,getBoundingClientRect:()=>({width:300,height:200})}]}
  });
  const value=await fake.manager.poll(login.challenge_id);assert.equal(value.status,'verification_required');assert.equal(context.probes.length,0);assert.equal(fake.manager.challenges.get(login.challenge_id).delivery,null);
  for(const unsafe of ['http://aq.jd.com/certified/index','https://aq.jd.com.evil.invalid/certified/index','https://name:secret@aq.jd.com/certified/index','https://aq.jd.com:444/certified/index']){frameSrc=unsafe;const state=await fake.manager.snapshot(fake.manager.challenges.get(login.challenge_id));assert.equal(state.verification_required,false);}
  assert.equal(context.probes.length,0);
});
test('captcha appearing during a successful read-only probe still blocks credential delivery',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-a'),context=fake.contexts[0];context.jar=[cookie()];context.auth=true;
  const get=context.request.get;context.request.get=async(...args)=>{const response=await get(...args);context.qr.verification_required=true;return response;};
  assert.equal((await fake.manager.poll(login.challenge_id)).status,'verification_required');assert.equal(fake.manager.challenges.get(login.challenge_id).delivery,null);
});
test('a transient SSO execution-context change is not reported as an official challenge',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-a'),context=fake.contexts[0];
  const evaluate=context.page.evaluate;
  context.page.evaluate=async()=>{throw new Error('SYNTHETIC_CONTEXT_DESTROYED');};
  let value=await fake.manager.poll(login.challenge_id);assert.equal(value.status,'pending');assert.equal(value.phase,'verifying');
  context.jar=[cookie()];context.auth=true;value=await fake.manager.poll(login.challenge_id);assert.equal(value.status,'pending');assert.equal(context.probes.length,0);
  context.page.evaluate=evaluate;assert.equal((await fake.manager.poll(login.challenge_id)).status,'confirmed');
});
test('a visible captcha on a known home page prevents probing and suppresses the QR',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-a'),context=fake.contexts[0];
  context.page.currentUrl='https://www.jd.com/index.html';context.jar=[cookie()];context.auth=true;context.qr.verification_required=true;
  const value=await fake.manager.poll(login.challenge_id);assert.equal(value.status,'verification_required');assert.equal(value.qr_status,'unavailable');assert.equal(context.probes.length,0);
  await assert.rejects(()=>fake.manager.qr(login.challenge_id),error=>error.kind==='qr_not_ready');
});
test('private phases distinguish waiting, actual scanned DOM and session verification',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-a'),context=fake.contexts[0];
  assert.equal(login.phase,'waiting_scan');assert.equal((await fake.manager.poll(login.challenge_id)).phase,'waiting_scan');
  context.qr.scanned=true;assert.equal((await fake.manager.poll(login.challenge_id)).phase,'scanned');
  context.jar=[cookie()];assert.equal((await fake.manager.poll(login.challenge_id)).phase,'verifying');
});

test('only exact HTTPS auth hosts permit platform-defined paths while signout and non-auth destinations remain denied',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-a'),context=fake.contexts[0];
  for(const value of ['https://passport.jd.com/uc/SYNTHETIC_AUTH_NEXT?ticket=SYNTHETIC_SECRET','https://sso.jd.com/SYNTHETIC_DYNAMIC_AUTH/next?return=SYNTHETIC_SECRET']){
    assert.equal(jdNavigation(value),true);assert.equal((await route(context,value)).action,'continue');context.page.currentUrl=value;
    const pending=await fake.manager.poll(login.challenge_id);assert.equal(pending.status,'pending');assert.equal(pending.phase,'verifying');assert.equal(context.probes.length,0);
  }
  for(const value of ['https://passport.jd.com.evil.invalid/uc/login','https://evil-passport.jd.com/uc/login','https://sso.jd.com.evil.invalid/next','http://passport.jd.com/uc/login','https://sso.jd.com:444/next','https://name:secret@sso.jd.com/next','https://cashier.jd.com/pay','https://trade.jd.com/cancel','https://order.jd.com/cancel.action','https://sso.jd.com/pay','https://passport.jd.com/uc/logout','https://passport.jd.com/uc/logout/','https://sso.jd.com/user/signout','https://passport.jd.com/LOGOUT.aspx','https://sso.jd.com/api/userSignOut.action','https://passport.jd.com/uc/%6cogout','https://sso.jd.com/uc%2fsignout']){
    assert.equal(jdNavigation(value),false,value);assert.equal((await route(context,value)).action,'abort');
  }
  context.page.currentUrl='https://sso.jd.com/SYNTHETIC_DYNAMIC_AUTH/next';context.jar=[cookie()];
  assert.equal((await fake.manager.poll(login.challenge_id)).status,'pending');context.auth=true;
  assert.equal((await fake.manager.poll(login.challenge_id)).status,'confirmed');assert(context.probes.every(probe=>probe.url===JD_SESSION_URL));
});

test('cached diagnostic has no DOM, cookie, probe, navigation or lifecycle side effects even after expiration',async t=>{
  const fake=setup({ttl:100});t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-a'),context=fake.contexts[0],challenge=fake.manager.challenges.get(login.challenge_id);
  await route(context,'https://unknown-auth.jd.com/SYNTHETIC_NEXT?ticket=SYNTHETIC_SECRET#SYNTHETIC_FRAGMENT');context.page.currentUrl='chrome-error://chromewebdata/';
  challenge.lastPhase='verifying';
  context.page.evaluate=async()=>{throw new Error('diagnostic_must_not_evaluate');};context.cookies=async()=>{throw new Error('diagnostic_must_not_read_cookies');};context.request.get=async()=>{throw new Error('diagnostic_must_not_probe');};
  const before={expires:challenge.expires_at,lastProbe:challenge.lastProbe,lastStart:fake.manager.holder('synthetic-a').lastStart};
  const pending=fake.manager.diagnostic(login.challenge_id);
  assert.deepEqual(pending,{status:'pending',phase:'verifying',navigation:{host:'unknown-auth.jd.com',path:'/SYNTHETIC_NEXT',reason:'blocked_navigation',protocol:'https:',has_userinfo:false,port:''}});
  assert.equal(JSON.stringify(pending).includes('SYNTHETIC_SECRET'),false);assert.equal(JSON.stringify(pending).includes('SYNTHETIC_FRAGMENT'),false);
  fake.advance(101);assert.equal(fake.manager.diagnostic(login.challenge_id).status,'expired');assert.equal(context.closed,false);
  assert.deepEqual({expires:challenge.expires_at,lastProbe:challenge.lastProbe,lastStart:fake.manager.holder('synthetic-a').lastStart},before);
  assert.equal(fake.contexts.length,1);assert.equal(context.events.length,0);assert.equal(challenge.delivery,null);assert.equal(context.probes.length,0);
  await fake.manager.cleanup();assert.equal(context.closed,true);assert.equal(fake.manager.diagnostic(login.challenge_id).status,'expired');
  fake.advance(100);await fake.manager.cleanup();assert.throws(()=>fake.manager.diagnostic(login.challenge_id),error=>error.kind==='expired'&&error.status===410);
});

test('diagnostic response never includes a confirmed credential delivery or input state and survives ACK as metadata',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const {login,context,result}=await confirmed(fake);
  context.page.currentUrl='https://sso.jd.com/SYNTHETIC_NEXT?ticket=SYNTHETIC_PRIVATE_TICKET';
  const probes=context.probes.length,diagnostic=fake.manager.diagnostic(login.challenge_id);
  assert.deepEqual(diagnostic,{status:'confirmed',phase:'verifying',navigation:{host:'sso.jd.com',path:'/SYNTHETIC_NEXT',reason:'current_document',protocol:'https:',has_userinfo:false,port:''}});
  for(const field of ['credentials','cookie','account_id','export_id','query','body','input'])assert.equal(Object.hasOwn(diagnostic,field),false);
  assert.equal(JSON.stringify(diagnostic).includes('SYNTHETIC_PRIVATE_TICKET'),false);assert.equal(JSON.stringify(diagnostic).includes('thor'),false);assert.equal(context.probes.length,probes);
  await fake.manager.ack(login.challenge_id,result.export_id);assert.equal(context.closed,true);assert.deepEqual(fake.manager.diagnostic(login.challenge_id),diagnostic);
});
test('navigation diagnostic distinguishes protocol, userinfo presence and numeric port without exposing their secrets',async t=>{
  const fake=setup();t.after(()=>fake.manager.close());const login=await fake.manager.start('synthetic-navigation-meta'),context=fake.contexts[0];
  const blocked='http://SYNTHETIC_USERNAME:SYNTHETIC_PASSWORD@passport.jd.com:8080/relay/loginRelay?ticket=SYNTHETIC_TICKET#fragment';
  assert.equal((await route(context,blocked)).action,'abort');
  const value=fake.manager.diagnostic(login.challenge_id);
  assert.deepEqual(value.navigation,{host:'passport.jd.com',path:'/relay/loginRelay',reason:'blocked_navigation',protocol:'http:',has_userinfo:true,port:'8080'});
  assert.equal(JSON.stringify(value).includes('SYNTHETIC'),false);
  context.navigation=null;fake.manager.challenges.get(login.challenge_id).navigation.blocked=null;context.page.currentUrl='chrome-error://chromewebdata/';
  assert.deepEqual(fake.manager.diagnostic(login.challenge_id).navigation,{host:'internal',path:'/',reason:'unsupported_document',protocol:'internal',has_userinfo:false,port:''});
});

test('dedicated diagnostic GET is private, query-free and read-only without credential delivery or a fresh auth request',async t=>{
  const key='b'.repeat(64),fake=setup({ttl:100}),server=createServer({},key,fake.manager);t.after(async()=>{await fake.manager.close();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));});
  const login=await fake.manager.start('synthetic-account'),context=fake.contexts[0];
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const base='http://127.0.0.1:'+server.address().port,path='/v1/jd/auth/'+login.challenge_id+'/diagnostic',headers={'x-parcel-browser-key':key};
  for(const unsafe of [{},{'x-parcel-browser-key':'wrong'},{...headers,Origin:'https://synthetic.invalid'}])assert.equal((await fetch(base+path,{headers:unsafe})).status,401);
  assert.equal((await fetch(base+path+'?ticket=SYNTHETIC_PRIVATE',{headers})).status,400);
  assert.equal((await fetch(base+path,{method:'POST',headers})).status,404);
  assert.equal((await fetch(base+'/v1/jd/auth/'+'0'.repeat(48)+'/diagnostic',{headers})).status,410);
  assert.equal((await fetch(base+'/v1/jd/auth/not-a-challenge/diagnostic',{headers})).status,404);
  fake.advance(101);const response=await fetch(base+path,{headers}),body=await response.json();
  assert.equal(response.status,200);assert.match(response.headers.get('content-type'),/application\/json/);assert.equal(response.headers.get('cache-control'),'no-store');
  assert.deepEqual(body,{status:'expired',phase:'waiting_scan',navigation:{host:'passport.jd.com',path:'/new/login.aspx',reason:'current_document',protocol:'https:',has_userinfo:false,port:''}});
  assert.equal(context.closed,false);assert.equal(context.probes.length,0);assert.equal(context.events.length,0);assert.equal(fake.contexts.length,1);assert.equal(fake.manager.challenges.get(login.challenge_id).delivery,null);
});

test('JD credential delivery is unavailable on unauthenticated or browser-Origin worker routes',async t=>{
  const key='b'.repeat(64),fake=setup(),server=createServer({},key,fake.manager);t.after(async()=>{await fake.manager.close();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));});
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const base='http://127.0.0.1:'+server.address().port;
  const headers={'content-type':'application/json','x-parcel-browser-key':key};
  const start=await fetch(base+'/v1/jd/auth/start',{method:'POST',headers,body:JSON.stringify({account_id:'synthetic-account'})});assert.equal(start.status,200);const login=await start.json();
  fake.contexts[0].jar=[cookie()];fake.contexts[0].auth=true;
  for(const forbidden of [{headers:{'content-type':'application/json'}},{headers:{...headers,Origin:'http://untrusted.invalid'}}]){
    const response=await fetch(base+'/v1/jd/auth/'+login.challenge_id+'/poll',{method:'POST',...forbidden,body:'{}'});assert.equal(response.status,401);const body=await response.text();assert.equal(body.includes('SYNTHETIC_THOR'),false);assert.equal(body.includes('credentials'),false);
  }
  const health=await fetch(base+'/healthz');assert.deepEqual(await health.json(),{ok:true});
  const response=await fetch(base+'/v1/jd/auth/'+login.challenge_id+'/poll',{method:'POST',headers,body:'{}'});assert.equal(response.status,200);const confirmed=await response.json();assert.equal(confirmed.credentials.cookie,'thor=SYNTHETIC_THOR');
  const ack=await fetch(base+'/v1/jd/auth/'+login.challenge_id+'/ack',{method:'POST',headers,body:JSON.stringify({export_id:confirmed.export_id})});assert.equal(ack.status,200);
  assert.equal((await fetch(base+'/v1/jd/auth/'+login.challenge_id+'/frame',{headers})).status,410);
  assert.equal((await fetch(base+'/v1/jd/auth/start',{method:'POST',headers,body:JSON.stringify({account_id:'synthetic-b',cookie:'SYNTHETIC_PRIVATE'})})).status,400);
});
