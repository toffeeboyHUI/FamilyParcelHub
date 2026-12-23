import test from 'node:test';
import assert from 'node:assert/strict';
import { Readable } from 'node:stream';
import { runInNewContext } from 'node:vm';
import { pcEmptyEnvelope, emptyInput, JDOrderVerifier, JD_EMPTY_SCOPE } from '../jd-orders.mjs';
import { jdCookieCredentials, JDAuthManager } from '../jd-browser.mjs';
import { createServer } from '../server.mjs';

// Synthetic browser and transport only, never a JD account or real request.
const COOKIE='thor=SYNTHETIC_TICKET; pin=SYNTHETIC_BUYER';
const input=()=>({cookie:COOKIE,scope:JD_EMPTY_SCOPE});
const envelope=()=>({revision:2,success:true,traceId:'SYNTHETIC_TRACE',requestId:'SYNTHETIC_REQUEST',recycleType:0});
function setup(options={}){
  const contexts=[],requests=[];let browserClosed=0;
  const engine=async()=>({async close(){browserClosed++;},async newContext(metadata){
    const handlers={};const context={metadata,closed:false,jar:[],async addCookies(cookies){this.jar=structuredClone(cookies);},
      async cookies(){if(options.cookiesHook)await options.cookiesHook(context);const jar=structuredClone(this.jar);if(options.changedPin)jar.find(v=>v.name==='pin').value='SYNTHETIC_OTHER';return jar;},
      async close(){this.closed=true;},on(event,handler){handlers[event]=handler;},async route(_,handler){this.handler=handler;},
      request:{async get(url,params){requests.push({url,params});return {status:()=>options.sessionStatus??200,body:async()=>Buffer.from(options.sessionBody??JSON.stringify({Identity:{IsAuthenticated:options.auth??true}}))};}},
      async newPage(){return page;}};
    const page={async goto(){
      if(options.top){await context.handler({request:()=>({url:()=>options.top,method:()=> 'GET',isNavigationRequest:()=>true,frame:()=>({parentFrame:()=>options.child?{}:null})}),abort:async()=>{},continue:async()=>{throw Error('must not visit');}});return;}
      const body={page:1,s:4096,d:1,...options.body};
      const url='https://api.m.jd.com/api?functionId=pcorder_center_list&h5st='+(options.signed===false?'':'SYNTHETIC_SIGNATURE')+'&x-api-eid-token='+(options.eid===false?'':'SYNTHETIC_EID');
      const request={url:()=>url,method:()=> 'POST',postData:()=>new URLSearchParams({body:JSON.stringify(body)}).toString(),isNavigationRequest:()=>false};
      for(let count=0;count<(options.count??1);count++){
        context.lastListRequest=request;const route={request:()=>request,continued:false,async continue(){this.continued=true;},async abort(){}};await context.handler(route);
        if(route.continued)handlers.response({url:()=>url,request:()=>request,status:()=>options.listStatus??200,headers:()=>({}),body:async()=>Buffer.from(JSON.stringify(options.raw??envelope()))});
      }
    },async waitForSelector(selector,params){assert.equal(selector,'[class^="emptyStateWrapper-"] [class^="message-"]');assert.equal(params.state,'visible');if(options.hidden)throw Error('SYNTHETIC_PRIVATE_DOM');if(options.waitHook)await options.waitHook(context);},
    async evaluate(callback){
      if(options.evaluate)return options.evaluate(callback);
      return {scope:true,empty:true,login:false,legacyRows:0,modernRows:0,verification:false,failure:false,...options.dom};}};
    context.page=page;contexts.push(context);return context;
  }});
  const verifier=new JDOrderVerifier({engine,exportCookies:jdCookieCredentials,timeout:20});
  return {verifier,engine,contexts,requests,browserClosed:()=>browserClosed};
}

test('observed envelope is a candidate only with exact non-error ordinary-view fields',()=>{
  assert.equal(pcEmptyEnvelope(envelope()),true);
  for(const raw of [null,[],{}, {...envelope(),revision:1},{...envelope(),success:1},{...envelope(),recycleType:1},
    {...envelope(),data:null},{...envelope(),body:{orderList:[]}},{...envelope(),code:3},{...envelope(),error:'unknown'},
    {...envelope(),requestId:''},{...envelope(),traceId:'SYNTHETIC\nPRIVATE'}])assert.equal(pcEmptyEnvelope(raw),false);
});
test('input permits only bounded flat desktop cookies and fixed recent scope',()=>{
  assert.equal(emptyInput(input()).length,2);
  for(const value of [null,{}, {...input(),url:'https://evil.example'}, {...input(),scope:'all'},
    {...input(),cookie:'pt_key=SYNTHETIC; pt_pin=SYNTHETIC'}, {...input(),cookie:COOKIE+'; pin=OTHER'},
    {...input(),cookie:COOKIE+'\nHEADER=BAD'}, {...input(),cookie:'x'.repeat(32001)}, {...input(),cookie:COOKIE+'; x=hello world'}])assert.throws(()=>emptyInput(value));
});
test('fresh session plus exactly signed natural first-page list and visible official empty page proves only recent scope',async()=>{
  const fake=setup(),result=await fake.verifier.verify(input());
  assert.equal(result.status,'verified_empty');assert.equal(result.scope,JD_EMPTY_SCOPE);
  assert(Object.values(result.evidence).every(value=>value===true));assert.equal(result.credentials.cookie,COOKIE);
  assert.equal(fake.requests.length,1);assert.equal(fake.requests[0].params.maxRedirects,0);
  assert.equal(fake.requests[0].params.headers.Referer,'https://www.jd.com/');
  assert(!('userAgent' in fake.contexts[0].metadata));assert(!('storageState' in fake.contexts[0].metadata));
  assert.equal(fake.contexts[0].closed,true);await fake.verifier.close();assert.equal(fake.browserClosed(),0);
});
for(const [label,options,kind]of [
  ['false official session',{auth:false},'auth_expired'],['unknown session',{sessionBody:'{}'},'schema'],
  ['string authentication',{auth:'true'},'schema'],['session rate limit',{sessionStatus:429},'rate_limited'],
  ['natural list rate limit',{listStatus:429},'rate_limited'],['list HTTP failure',{listStatus:403},'schema'],
  ['real nonempty list',{raw:{success:true,data:{orderList:[{orderId:'SYNTHETIC'}]}}},'schema'],
  ['only raw candidate no visible empty',{hidden:true},'schema'],['login controls',{dom:{login:true}},'schema'],
  ['existing HTML rows',{dom:{legacyRows:1}},'schema'],['changed scope',{dom:{scope:false}},'schema'],
  ['visible modern order row',{dom:{modernRows:1}},'schema'],
  ['visible verification',{dom:{verification:true}},'schema'],['visible error',{dom:{failure:true}},'schema'],
  ['wrong filters',{body:{d:2}},'schema'],['keyword search',{body:{keyword:'SYNTHETIC'}},'schema'],
  ['missing natural signature',{signed:false},'schema'],['missing natural eid',{eid:false},'schema'],
  ['duplicate list reads',{count:2},'schema'],['changed principal',{changedPin:true},'schema'],
  ['official verification',{top:'https://aq.jd.com/certified/index'},'verification_required'],
  ['iframe verification',{top:'https://aq.jd.com/certified/index',child:true},'verification_required'],
  ['iframe login',{top:'https://passport.jd.com/new/login.aspx',child:true},'auth_expired'],
  ['new login required',{top:'https://passport.jd.com/new/login.aspx'},'auth_expired'],
  ['untrusted redirect',{top:'https://evil.example/'},'schema']]){
  test('empty proof rejects '+label+' and closes only candidate',async()=>{
    const fake=setup(options);await assert.rejects(()=>fake.verifier.verify(input()),error=>error.kind===kind&&!String(error).includes('SYNTHETIC_PRIVATE'));
    assert(fake.contexts.every(c=>c.closed));assert.equal(fake.browserClosed(),0);await fake.verifier.close();
  });
}
test('two verifications keep cookies isolated and closed verifier cannot reopen a context',async()=>{
  const fake=setup();const a=input(),b={...input(),cookie:'thor=SYNTHETIC_B; pin=SYNTHETIC_B'};
  const results=await Promise.all([fake.verifier.verify(a),fake.verifier.verify(b)]);
  assert.equal(results[0].credentials.cookie,a.cookie);assert.equal(results[1].credentials.cookie,b.cookie);
  assert.equal(await fake.verifier.queue,undefined);
  assert.equal(fake.contexts.length,2);assert(fake.contexts.every(c=>c.closed));await fake.verifier.close();
  await assert.rejects(()=>fake.verifier.verify(input()));assert.equal(fake.contexts.length,2);
});
test('manager owns verifier lifetime without creating an auth challenge',async()=>{
  const fake=setup(),manager=new JDAuthManager({engine:fake.engine});
  assert.equal((await manager.verifyEmpty(input())).status,'verified_empty');
  assert.equal(manager.challenges.size,0);assert.equal(manager.active.size,0);await manager.close();assert.equal(fake.browserClosed(),0);
});
test('late verification and duplicate list during DOM wait cannot reuse a prior positive response',async()=>{
  for(const kind of ['verification','duplicate']){
    const fake=setup({waitHook:async context=>{
      const request=kind==='duplicate'?context.lastListRequest:{url:()=> 'https://aq.jd.com/certified/index',method:()=> 'GET',isNavigationRequest:()=>true,frame:()=>({parentFrame:()=>({})})};
      await context.handler({request:()=>request,abort:async()=>{},continue:async()=>assert.fail('late navigation must not continue')});
    }});
    await assert.rejects(()=>fake.verifier.verify(input()),error=>error.kind===(kind==='verification'?'verification_required':'schema'));
    assert(fake.contexts.every(c=>c.closed));await fake.verifier.close();
  }
});
test('close during final cookie read cannot export a verified empty result',async()=>{
  let release,entered;const gate=new Promise(resolve=>release=resolve),reading=new Promise(resolve=>entered=resolve);
  const fake=setup({cookiesHook:async()=>{entered();await gate;}});
  const action=fake.verifier.verify(input());await reading;const closing=fake.verifier.close();release();
  await assert.rejects(()=>action,error=>error.kind==='schema');await closing;assert(fake.contexts.every(c=>c.closed));
});
test('real DOM proof callback rejects visible modern orders, errors and auth frames while hidden old rows do not count',async()=>{
  function element(text='',visible=true,src='') {return {textContent:text,src,getBoundingClientRect:()=>({width:visible?100:0,height:20})};}
  for(const scenario of ['empty','hidden-row','modern-row','visible-error','auth-frame','wrong-empty-text']){
    const fake=setup({evaluate(callback){
      const empty=element(scenario==='wrong-empty-text'?'SYNTHETIC_OTHER':'没有相关订单哦~');
      const document={querySelector(selector){return selector.includes('emptyStateWrapper')?empty:null;},querySelectorAll(selector){
        if(selector.includes('orderCard'))return ['modern-row','hidden-row'].includes(scenario)?[element('',scenario==='modern-row')]:[];
        if(selector.includes('role='))return scenario==='visible-error'?[element('合成：验证失败')]:[];
        if(selector==='iframe[src]')return scenario==='auth-frame'?[element('',true,'https://aq.jd.com/certified/index')]:[];
        return [];
      }};
      return runInNewContext('('+callback.toString()+')()',{URL,document,location:{href:'https://order.jd.com/center/list.action?search=0&d=1&s=4096&page=1'},getComputedStyle:()=>({visibility:'visible',display:'block'})});
    }});
    if(['empty','hidden-row'].includes(scenario))assert.equal((await fake.verifier.verify(input())).status,'verified_empty');
    else await assert.rejects(()=>fake.verifier.verify(input()),error=>error.kind==='schema');
    await fake.verifier.close();
  }
});
async function invoke(server,{headers={},value=input(),path='/v1/jd/orders/verify-empty'}={}){
  const request=Readable.from([Buffer.from(JSON.stringify(value))]);Object.assign(request,{url:path,method:'POST',headers:{'content-type':'application/json','x-parcel-browser-key':'a'.repeat(64),...headers}});
  const response={headersSent:false,writeHead(status,headers){this.status=status;this.headers=headers;this.headersSent=true;},end(bytes){this.bytes=bytes;}};
  await server.listeners('request')[0](request,response);return response;
}
test('new verifier RPC is private, no-store, bounded independently of legacy inputs',async()=>{
  const calls=[];const server=createServer({},'a'.repeat(64),{async verifyEmpty(value){calls.push(value);return {status:'verified_empty'};}});
  assert.equal((await invoke(server)).status,200);assert.equal(calls.length,1);
  for(const options of [{headers:{origin:'https://evil.example'}},{headers:{'x-parcel-browser-key':'bad'}},{path:'/v1/jd/orders/verify-empty?url=evil'},{value:{...input(),url:'evil'}},{value:{...input(),cookie:'x'.repeat(40000)}}])assert((await invoke(server,options)).status>=400);
  assert.equal(calls.length,1);assert.equal((await invoke(server)).headers['cache-control'],'no-store');
});
