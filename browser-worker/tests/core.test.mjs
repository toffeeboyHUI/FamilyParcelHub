import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdir,mkdtemp,readFile,writeFile,rm,readdir,stat,symlink } from 'node:fs/promises';
import path from 'node:path';
import { accountId,generation,rpcSecret,authenticated,EncryptedProfiles,WorkerError,classifyEndpoint,responseFailure,CaptureBundle,PaginationEvidence,validateInput,officialPage,safePayload } from '../core.mjs';

const temporaryRoot=path.resolve(import.meta.dirname,'../../work/browser-worker-tests');
async function fixture(t){
  await mkdir(temporaryRoot,{recursive:true});const directory=await mkdtemp(path.join(temporaryRoot,'synthetic-'));
  t.after(async()=>{if(!path.resolve(directory).startsWith(temporaryRoot+path.sep))throw new Error('Unsafe test cleanup path');await rm(directory,{recursive:true,force:true});});
  return directory;
}
const state=(id='synthetic-account',version=2)=>({account_id:id,generation:version,storage_state:{cookies:[{name:'synthetic_cookie',value:'SYNTHETIC_SECRET_ONLY',domain:'.yangkeduo.com',path:'/'}],origins:[{origin:'https://mobile.yangkeduo.com',indexedDB:[{name:'synthetic-db',version:1,stores:[]}]}]},session_storage:[{origin:'https://mobile.yangkeduo.com',values:{synthetic:'SYNTHETIC_SESSION_ONLY'}}]});
const endpoint={kind:'list',endpoint:'order_list_v4'};
test('guarded renewal atomically preserves old profile if authorization changes before commit',async t=>{
  const directory=await fixture(t),profiles=await EncryptedProfiles.open(directory),old=state();
  await profiles.save(old.account_id,old);
  const before=await readFile(profiles.file(old.account_id));let checks=0;
  await assert.rejects(()=>profiles.saveGuarded(old.account_id,state(old.account_id,3),()=>++checks===1),e=>e.kind==='stale_generation');
  assert.deepEqual(await readFile(profiles.file(old.account_id)),before);
  assert.equal((await readdir(directory)).filter(n=>n.endsWith('.tmp')).length,0);
  await profiles.saveGuarded(old.account_id,state(old.account_id,3),()=>true);
  assert.equal((await profiles.load(old.account_id)).generation,3);
});
function page(capture,orders,offset='',number=1){return capture.accept(endpoint,200,{orders},{type:'all',page:number,size:10,offset});}

test('account IDs reject traversal, separators, encoded paths and empty values',()=>{
  for(const id of ['../x','a/b','a\\b','%2e%2e','',null,'汉字','a'.repeat(81)])assert.throws(()=>accountId(id),WorkerError);
  assert.equal(accountId('synthetic_A-1'),'synthetic_A-1');
});
test('generation must be a nonnegative safe integer',()=>{
  for(const value of [-1,true,'1',null,1.5,Infinity,Number.MAX_SAFE_INTEGER+1])assert.throws(()=>generation(value),WorkerError);
  assert.equal(generation(0),0);
});
test('RPC secret is stable, private binary bytes and exact constant-time header proof',async t=>{
  const directory=await fixture(t),first=await rpcSecret(directory),second=await rpcSecret(directory);
  assert.equal(first,second);assert.equal((await readFile(path.join(directory,'rpc.key'))).length,32);
  assert.equal(authenticated(first,first),true);
  for(const header of [undefined,'',first+'0',first.toUpperCase(),'0'.repeat(64),[first]])assert.equal(authenticated(header,first),false);
  if(process.platform!=='win32'){assert.equal((await stat(directory)).mode&0o777,0o700);assert.equal((await stat(path.join(directory,'rpc.key'))).mode&0o777,0o600);}
});
test('encrypted snapshots round trip IndexedDB/sessionStorage without plaintext credentials',async t=>{
  const directory=await fixture(t),profiles=await EncryptedProfiles.open(directory),original=state();await profiles.save(original.account_id,original);
  const disk=await readFile(profiles.file(original.account_id),'utf8');
  for(const value of ['SYNTHETIC_SECRET_ONLY','SYNTHETIC_SESSION_ONLY','synthetic_cookie','indexedDB'])assert.equal(disk.includes(value),false);
  assert.deepEqual(await profiles.load(original.account_id),original);
  const restored=await EncryptedProfiles.open(directory);assert.deepEqual(await restored.load(original.account_id),original);
});
test('AES-GCM ciphertext tampering and another account filename cannot decrypt',async t=>{
  const directory=await fixture(t),profiles=await EncryptedProfiles.open(directory);await profiles.save('synthetic-account',state());
  const envelope=JSON.parse(await readFile(profiles.file('synthetic-account'),'utf8'));envelope.tag=Buffer.alloc(16).toString('base64');
  await writeFile(profiles.file('synthetic-account'),JSON.stringify(envelope));await assert.rejects(()=>profiles.load('synthetic-account'),error=>error.kind==='state_error');
  await profiles.save('synthetic-account',state());await writeFile(profiles.file('another'),await readFile(profiles.file('synthetic-account')));
  await assert.rejects(()=>profiles.load('another'),error=>error.kind==='state_error');
});
test('replacing a verified snapshot leaves one encrypted file and no plaintext temporary',async t=>{
  const directory=await fixture(t),profiles=await EncryptedProfiles.open(directory);await profiles.save('synthetic-account',state());await profiles.save('synthetic-account',state('synthetic-account',3));
  assert.equal((await profiles.load('synthetic-account')).generation,3);assert.deepEqual((await readdir(directory)).sort(),['state.key','synthetic-account.state.enc']);
});
test('invalid snapshot never overwrites old verified ciphertext',async t=>{
  const directory=await fixture(t),profiles=await EncryptedProfiles.open(directory);await profiles.save('synthetic-account',state());
  const old=await readFile(profiles.file('synthetic-account'));
  await assert.rejects(()=>profiles.save('synthetic-account',state('other',3)),WorkerError);
  assert.deepEqual(await readFile(profiles.file('synthetic-account')),old);assert.equal(await profiles.load('not-yet-authorized'),null);
});
test('profile and secret symlinks are refused',async t=>{
  if(process.platform==='win32'){t.skip('Windows symlink creation can require elevated developer permissions');return;}
  const directory=await fixture(t),target=path.join(directory,'target');await writeFile(target,Buffer.alloc(32));await symlink(target,path.join(directory,'rpc.key'));
  await assert.rejects(()=>rpcSecret(directory),WorkerError);
  const profiles=await EncryptedProfiles.open(directory);await symlink(target,profiles.file('synthetic-account'));await assert.rejects(()=>profiles.load('synthetic-account'),WorkerError);
});
test('only precise known official HTTPS response paths are accepted',()=>{
  assert.equal(classifyEndpoint('https://mobile.yangkeduo.com/proxy/api/api/aristotle/order_list_v4').kind,'list');
  assert.equal(classifyEndpoint('https://api.pinduoduo.com/api/aristotle/order_list_v3').endpoint,'order_list_v3');
  assert.deepEqual(classifyEndpoint('https://mobile.yangkeduo.com/proxy/api/order/SYNTHETIC/shipping'),{kind:'shipping',order_sn:'SYNTHETIC'});
  for(const url of ['https://evil.example/proxy/api/order/x','https://mobile.yangkeduo.com.evil.example/proxy/api/order/x','http://mobile.yangkeduo.com/proxy/api/order/x','https://mobile.yangkeduo.com/proxy/api/order/x/cancel'])assert.equal(classifyEndpoint(url),null);
});
test('programmatic navigation cannot target arbitrary pages or mutation routes',()=>{
  assert.equal(officialPage('https://mobile.yangkeduo.com/order.html?order_sn=SYNTHETIC'),'https://mobile.yangkeduo.com/order.html?order_sn=SYNTHETIC');
  for(const url of ['https://mobile.yangkeduo.com/pay.html','https://mobile.yangkeduo.com:444/orders.html','https://evil.example/orders.html','javascript:alert(1)','https://u:p@mobile.yangkeduo.com/orders.html'])assert.equal(officialPage(url),null);
});
test('official authentication, verification, rate and unknown failures remain distinct',()=>{
  assert.equal(responseFailure(200,{error_code:40001}).kind,'auth_expired');assert.equal(responseFailure(424,null).kind,'verification_required');
  for(const code of [40017,45054,54001,54002,54003])assert.equal(responseFailure(200,{error_code:code}).kind,'verification_required');
  assert.equal(responseFailure(429,null).kind,'rate_limited');assert.equal(responseFailure(200,{success:false}).kind,'upstream_error');assert.equal(responseFailure(200,{error_code:999999}).kind,'upstream_error');
  assert.equal(responseFailure(200,{orders:[]}),null);
});
test('explicit success/ok must be true and nonempty errors never become empty success',()=>{
  for(const key of ['success','ok'])for(const value of [false,'false','true',1,0,null]){
    const capture=new CaptureBundle('synthetic',0);capture.accept(endpoint,200,{orders:[],[key]:value},{type:'all',page:1,offset:0});
    assert.equal(capture.validList(),false);assert.equal(capture.failure().kind,'upstream_error');
  }
  for(const key of ['error','error_msg','errorMsg'])assert.equal(responseFailure(200,{orders:[],[key]:'SYNTHETIC_ERROR'}).kind,'upstream_error');
  assert.equal(responseFailure(200,{success:true,ok:true,orders:[]}),null);
});
test('missing or malformed orders is schema error, never authenticated empty success',()=>{
  for(const body of [{},{orders:null},{orders:[null]},{orders:[{}]},{orders:'[]'}]){const capture=new CaptureBundle('synthetic',0);capture.accept(endpoint,200,body);assert.equal(capture.validList(),false);assert.equal(capture.failure().kind,'schema');}
});
test('explicit successful empty list is valid authentication and termination evidence',()=>{
  const capture=new CaptureBundle('synthetic',0),pager=new PaginationEvidence();pager.add(page(capture,[]));
  assert.equal(capture.validList(),true);assert.equal(pager.complete,true);assert.equal(capture.result(true).orders.length,0);
});
test('short page without explicit next empty page never proves complete history',()=>{
  const capture=new CaptureBundle('synthetic',0),pager=new PaginationEvidence();pager.add(page(capture,[{order_sn:'SYNTHETIC-A'}]));assert.equal(pager.complete,false);
});
test('natural page metadata has sequential pages and real offset continuity',()=>{
  const capture=new CaptureBundle('synthetic',2),pager=new PaginationEvidence();
  for(const entry of [page(capture,[{order_sn:'SYNTHETIC-A',offset:'cursor-A'}],'',1),page(capture,[{order_sn:'SYNTHETIC-B',offset:'cursor-B'}],'cursor-A',2),page(capture,[],'cursor-B',3)])pager.add(entry);
  assert.equal(pager.complete,true);assert.equal(pager.stalled,false);const result=capture.result(true);
  assert.equal(result.pages[0].next_offset,result.pages[1].offset);assert.deepEqual(result.pages.map(p=>p.page),[1,2,3]);assert.equal(result.pages[2].terminal,true);assert.equal(result.orders.length,2);
});
test('isolated later empty page cannot be renumbered into complete empty history',()=>{
  const capture=new CaptureBundle('synthetic',2),pager=new PaginationEvidence();pager.add(page(capture,[],'SYNTHETIC_LATER_CURSOR',2));
  assert.equal(pager.complete,false);assert.equal(pager.stalled,true);const bundle=capture.result(true);
  assert.equal(bundle.complete,false);assert.equal(bundle.pages[0].page,2);assert.equal(bundle.pages[0].request_page,2);assert.equal(bundle.pages[0].offset,'SYNTHETIC_LATER_CURSOR');
});
test('missing request metadata and a noninitial cursor never prove a first empty page',()=>{
  for(const post of [{},{type:'all',page:1},{type:'all',page:1,offset:'SYNTHETIC_LATER_CURSOR'},{type:'all',page:1,offset:false}]){
    const capture=new CaptureBundle('synthetic',2);capture.accept(endpoint,200,{orders:[]},post);assert.equal(capture.result(true).complete,false);
  }
});
test('official initial numeric zero and constant page one use real v4 response cursors',()=>{
  const capture=new CaptureBundle('synthetic',2),pager=new PaginationEvidence();
  for(const entry of [page(capture,[{order_sn:'SYNTHETIC-A',offset:'cursor-A'}],0,1),page(capture,[{order_sn:'SYNTHETIC-B',offset:'cursor-B'}],'cursor-A',1),page(capture,[],'cursor-B',1)])pager.add(entry);
  assert.equal(pager.complete,true);assert.equal(pager.stalled,false);const bundle=capture.result(true);assert.equal(bundle.complete,true);
  assert.deepEqual(bundle.pages.map(page=>page.page),[1,1,1]);assert.equal(bundle.pages[0].next_offset,'cursor-A');assert.equal(bundle.pages[0].next_offset_source,'orders[-1].offset');
});
test('a later request offset cannot overwrite a contradictory real response cursor',()=>{
  const capture=new CaptureBundle('synthetic',2),pager=new PaginationEvidence();
  pager.add(page(capture,[{order_sn:'SYNTHETIC-A',offset:'real-cursor-A'}],0,1));pager.add(page(capture,[],'wrong-request-cursor',2));
  assert.equal(pager.complete,false);assert.equal(pager.stalled,true);const bundle=capture.result(true);assert.equal(bundle.complete,false);assert.equal(bundle.pages[0].next_offset,'real-cursor-A');
});
test('missing cursor cannot complete constant page one and v3 cursor preserves official fallback',()=>{
  const capture=new CaptureBundle('synthetic',2),pager=new PaginationEvidence();pager.add(page(capture,[{order_sn:'SYNTHETIC-A'}],0,1));pager.add(page(capture,[],'later-cursor',1));assert.equal(pager.complete,false);
  const v3=new CaptureBundle('synthetic',2);v3.accept({kind:'list',endpoint:'order_list_v3'},200,{orders:[{order_sn:'SYNTHETIC-A'}]},{type:'all',page:1,offset:0});
  assert.equal(v3.result(false).pages[0].next_offset,'SYNTHETIC-A');assert.equal(v3.result(false).pages[0].next_offset_source,'orders[-1].order_sn');
});
test('contradictory or unknown more flags cannot promote empty arrays to terminal evidence',()=>{
  for(const key of ['has_more','hasMore'])for(const value of [true,'false','true',null,0,1]){
    const capture=new CaptureBundle('synthetic',0);capture.accept(endpoint,200,{orders:[],[key]:value},{type:'all',page:1,offset:0});assert.equal(capture.validList(),false);assert.equal(capture.failure().kind,'schema');
  }
  const capture=new CaptureBundle('synthetic',0);capture.accept(endpoint,200,{orders:[],has_more:false},{type:'all',page:1,offset:0});assert.equal(capture.result(true).complete,true);
});
test('repeated requests or repeated order IDs stop pagination without false completion',()=>{
  for(const variant of ['same-request','same-order']){
    const capture=new CaptureBundle('synthetic',0),pager=new PaginationEvidence();pager.add(page(capture,[{order_sn:'SYNTHETIC-A'}]));
    pager.add(page(capture,[{order_sn:variant==='same-order'?'SYNTHETIC-A':'SYNTHETIC-B'}],variant==='same-order'?'cursor-A':'',variant==='same-order'?2:1));
    assert.equal(pager.stalled,true);assert.equal(pager.complete,false);
  }
});
test('mid-pagination verification is kept as failure and raw bundle contains no token fields',()=>{
  const capture=new CaptureBundle('synthetic',1);page(capture,[{order_sn:'SYNTHETIC-A',cookie:'SYNTHETIC_SECRET',nested:{anti_content:'SYNTHETIC_SIGNATURE'},tracking_number:'SYNTHETIC-WAYBILL'}]);
  capture.accept(endpoint,424,null);assert.equal(capture.failure().kind,'verification_required');const raw=JSON.stringify(capture.result(false));
  assert.equal(raw.includes('SYNTHETIC_SECRET'),false);assert.equal(raw.includes('SYNTHETIC_SIGNATURE'),false);assert.equal(raw.includes('SYNTHETIC-WAYBILL'),true);assert.equal(capture.result(false).complete,false);
});
test('capture keeps actual raw detail/shipping without inventing logistics timestamps',()=>{
  const capture=new CaptureBundle('synthetic',1);page(capture,[{order_sn:'SYNTHETIC-A'}]);
  capture.accept({kind:'detail',order_sn:'SYNTHETIC-A'},200,{expressInfo:{trackingNumber:'SYNTHETIC-WAYBILL'}});
  capture.accept({kind:'shipping',order_sn:'SYNTHETIC-A'},200,{shipping:{traces:[{info:'合成无时间事件'}]}});
  const bundle=capture.result(false);assert.equal(bundle.details[0].raw.expressInfo.trackingNumber,'SYNTHETIC-WAYBILL');assert.equal(Object.hasOwn(bundle.shipments[0].raw.shipping.traces[0],'time'),false);
});
test('empty or unrelated detail/shipping objects are schema failures rather than complete evidence',()=>{
  for(const [kind,raw]of [['detail',{}],['detail',{order_sn:'SYNTHETIC-A'}],['shipping',{shipping:{}}],['split',{result:{}}]]){
    const capture=new CaptureBundle('synthetic',1);page(capture,[{order_sn:'SYNTHETIC-A'}]);
    assert.equal(capture.accept({kind,order_sn:'SYNTHETIC-A'},200,raw),null);assert.equal(capture.failure().kind,'schema');
  }
});
test('new valid login observation can supersede an earlier anonymous auth rejection',()=>{
  const capture=new CaptureBundle('synthetic',0);capture.accept(endpoint,200,{error_code:40001});page(capture,[]);assert.ok(capture.lastValidList>capture.failures[0].observed);
  capture.accept(endpoint,424,null);assert.ok(capture.failures.at(-1).observed>capture.lastValidList);
});
test('input permits only bounded human actions, no JS, URL, selectors or shortcut escape',()=>{
  for(const input of [{kind:'click',x:0,y:843},{kind:'drag',from:{x:1,y:1},to:{x:389,y:843}},{kind:'type',text:'合成输入'},{kind:'key',key:'Tab'}])assert.equal(validateInput(input),input);
  for(const input of [{kind:'evaluate',js:'bad'},{kind:'click',x:390,y:10},{kind:'click',x:1,y:1,url:'https://evil.example'},{kind:'type',text:'x'.repeat(257)},{kind:'key',key:'Control+L'},{kind:'drag',from:{x:0,y:0},to:{x:-1,y:0}}])assert.throws(()=>validateInput(input),WorkerError);
});

const bootstrapStore=()=>({type:'all',useV4Api:true,orders:[{orderSn:'SYNTHETIC-FIRST',offset:'SYNTHETIC-SSR-CURSOR',expressInfo:{trackingNumber:'SYNTHETIC-WAYBILL'}}]});
const documentOrders='https://mobile.yangkeduo.com/orders.html?type=0';
test('SSR orders are separate document evidence and only a matching fresh XHR cursor can complete them',()=>{
  const capture=new CaptureBundle('synthetic',1),pager=new PaginationEvidence();
  const bootstrap=capture.acceptBootstrap(bootstrapStore(),documentOrders);pager.addBootstrap(bootstrap);
  assert.equal(capture.validList(),false);assert.equal(capture.lastValidList,0);assert.equal(capture.result(true).complete,false);
  const first=page(capture,[{order_sn:'SYNTHETIC-SECOND',offset:'SYNTHETIC-XHR-CURSOR'}],'SYNTHETIC-SSR-CURSOR',1);pager.add(first);
  const last=page(capture,[],'SYNTHETIC-XHR-CURSOR',1);pager.add(last);
  assert.equal(pager.complete,true);assert.equal(pager.stalled,false);assert.deepEqual([...pager.seenOrders],['SYNTHETIC-FIRST','SYNTHETIC-SECOND']);
  const bundle=capture.result(true);assert.equal(bundle.complete,true);assert.equal(bundle.pages.length,2);assert.equal(bundle.pages[0].offset,'SYNTHETIC-SSR-CURSOR');
  assert.equal(bundle.bootstrap.orders[0].orderSn,'SYNTHETIC-FIRST');assert.equal(bundle.bootstrap.orders[0].order_sn,'SYNTHETIC-FIRST');assert.equal(bundle.orders[0].express_info.trackingNumber,'SYNTHETIC-WAYBILL');
});
test('SSR mismatched cursor, repeated first page or a fabricated zero cannot complete the chain',()=>{
  for(const [offset,orders]of [['SYNTHETIC-WRONG',[]],[0,[]],['SYNTHETIC-SSR-CURSOR',[{order_sn:'SYNTHETIC-FIRST',offset:'SYNTHETIC-OTHER'}]]]){
    const capture=new CaptureBundle('synthetic',1),pager=new PaginationEvidence();pager.addBootstrap(capture.acceptBootstrap(bootstrapStore(),documentOrders));pager.add(page(capture,orders,offset,1));
    assert.equal(pager.stalled,true);assert.equal(capture.result(true).complete,false);
  }
});
test('untrusted origins, other tabs, empty SSR and inconsistent identities cannot become bootstrap proof',()=>{
  for(const [store,url]of [[bootstrapStore(),'https://example.invalid/orders.html?type=0'],[bootstrapStore(),documentOrders.replace('type=0','type=3')],
    [{...bootstrapStore(),type:'unreceived'},documentOrders],[{...bootstrapStore(),useV4Api:false},documentOrders],[{...bootstrapStore(),orders:[]},documentOrders],
    [{...bootstrapStore(),orders:[{orderSn:'SYNTHETIC-A',order_sn:'SYNTHETIC-B',offset:'cursor'}]},documentOrders],
    [{...bootstrapStore(),orders:[{orderSn:'SYNTHETIC-A'}]},documentOrders]]){
    const capture=new CaptureBundle('synthetic',1);assert.equal(capture.acceptBootstrap(store,url),null);assert.equal(capture.validList(),false);assert.equal(capture.result(true).complete,false);
  }
});
test('SSR detail and shipping retain source provenance, corresponding code, real events and no verification token',()=>{
  const capture=new CaptureBundle('synthetic',1),id='SYNTHETIC-A';
  const detail=capture.acceptDocument('detail',id,{orderSn:id,expressInfo:{trackingNumber:'SYNTHETIC-WAYBILL',traces:[{info:'合成运输',timestamp:123}]}},'https://mobile.yangkeduo.com/order.html?order_sn='+id);
  assert.equal(detail.source,'document');
  const shipping={traceData:{errorCode:0,verifyAuthToken:'SYNTHETIC_PRIVATE_TOKEN',shipping:{orderSn:id,trackingNumber:'SYNTHETIC-WAYBILL',traces:[{info:'合成入柜',timestamp:456}]}},cabinetData:{code:'SYNTHETIC-CODE'}};
  assert.ok(capture.acceptDocument('shipping',id,shipping,'https://mobile.yangkeduo.com/goods_express.html?order_sn='+id));
  const result=capture.result(false);assert.equal(result.details[0].raw.data.expressInfo.traces[0].timestamp,123);assert.equal(result.shipments[0].raw.store.cabinetData.code,'SYNTHETIC-CODE');
  assert.equal(result.shipments[0].document_path,'/goods_express.html');assert.equal(JSON.stringify(result).includes('SYNTHETIC_PRIVATE_TOKEN'),false);assert.equal(capture.validList(),false);
});
test('shipping cabinet is rejected when current order, embedded order or actual tracking evidence does not match',()=>{
  const id='SYNTHETIC-A',base={traceData:{shipping:{orderSn:id,trackingNumber:'SYNTHETIC-WAYBILL',traces:[]}},cabinetData:{code:'SYNTHETIC-CODE'}};
  for(const [value,url]of [[base,'https://mobile.yangkeduo.com/goods_express.html?order_sn=SYNTHETIC-B'],
    [{...base,traceData:{shipping:{...base.traceData.shipping,orderSn:'SYNTHETIC-B'}}},'https://mobile.yangkeduo.com/goods_express.html?order_sn='+id],
    [{...base,traceData:{shipping:{...base.traceData.shipping,order_sn:'SYNTHETIC-B'}}},'https://mobile.yangkeduo.com/goods_express.html?order_sn='+id],
    [{...base,traceData:{shipping:{...base.traceData.shipping,trackingNumber:''}}},'https://mobile.yangkeduo.com/goods_express.html?order_sn='+id]]){
    const capture=new CaptureBundle('synthetic',1);assert.equal(capture.acceptDocument('shipping',id,value,url),null);assert.equal(capture.result(false).shipments.length,0);
  }
});
