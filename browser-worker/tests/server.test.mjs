import test from 'node:test';
import assert from 'node:assert/strict';
import { Readable } from 'node:stream';
import { createServer } from '../server.mjs';
import { WorkerError } from '../core.mjs';

// Entirely synthetic in-process HTTP envelopes; no listening socket or browser.
const secret='a'.repeat(64),challenge='b'.repeat(48);
function manager(){
  return {calls:[],async login(id){this.calls.push(['login',id]);return {challenge_id:challenge,status:'pending',viewport:{width:390,height:844}};},
    async sync(id,version){this.calls.push(['sync',id,version]);return {schema_version:1,account_id:id,generation:version,orders:[],complete:true};},
    async frame(id){this.calls.push(['frame',id]);return Buffer.from([137,80,78,71]);},async qrFrame(id){this.calls.push(['qr',id]);return Buffer.from([137,80,78,71,13,10,26,10]);},async input(id,input){this.calls.push(['input',id,input]);return {ok:true};},async check(id,options){this.calls.push(['check',id,options]);return {authenticated:false,status:'pending'};},async commit(id,options){this.calls.push(['commit',id,options]);return {status:'confirmed'};},async finish(id){this.calls.push(['finish',id]);return {ok:true};}};
}
async function invoke(server,url,{method='POST',value={},headers={},raw}={}){
  const request=Readable.from([Buffer.from(raw??JSON.stringify(value))]);Object.assign(request,{url,method,headers:{'content-type':'application/json','x-parcel-browser-key':secret,...headers}});
  const response={headersSent:false,writeHead(status,headers){this.status=status;this.headers=headers;this.headersSent=true;},end(bytes){this.bytes=bytes||Buffer.alloc(0);}};
  await server.listeners('request')[0](request,response);return response;
}
function json(response){return JSON.parse(response.bytes.toString());}

test('health returns only ok and does not require or expose account authentication',async()=>{
  const fake=manager(),server=createServer(fake,secret),response=await invoke(server,'/healthz',{method:'GET',headers:{'x-parcel-browser-key':''}});
  assert.equal(response.status,200);assert.deepEqual(json(response),{ok:true});assert.deepEqual(fake.calls,[]);
});

test('resource counters are private read-only fixed fields and never expose dynamic account values',async()=>{
  const fake=manager();fake.resources=()=>{fake.calls.push(['resources']);return {browser_running:false,live_contexts:0,max_live_contexts:3,idle_shutdown_ms:15000,pdd_saved_accounts_loaded:2,pdd_active_login_challenges:0,pdd_diagnostics_cached:2,account_id:'SYNTHETIC_PRIVATE',cookie:'SYNTHETIC_PRIVATE'};};
  const jd={resources:()=>({jd_active_login_challenges:1,jd_active_order_checks:0})},server=createServer(fake,secret,jd);
  for(const headers of [{'x-parcel-browser-key':''},{origin:'https://example.invalid'}])assert.equal((await invoke(server,'/v1/resources',{method:'GET',headers})).status,401);
  assert.equal((await invoke(server,'/v1/resources?account=synthetic',{method:'GET'})).status,400);
  assert.equal((await invoke(server,'/v1/resources')).status,404);assert.deepEqual(fake.calls,[]);
  const response=await invoke(server,'/v1/resources',{method:'GET'});
  assert.equal(response.status,200);assert.equal(response.headers['cache-control'],'no-store');
  assert.deepEqual(json(response),{browser_running:false,live_contexts:0,max_live_contexts:3,idle_shutdown_ms:15000,pdd_saved_accounts_loaded:2,pdd_active_login_challenges:0,pdd_diagnostics_cached:2,jd_active_login_challenges:1,jd_active_order_checks:0});
  assert.equal(response.bytes.toString().includes('SYNTHETIC_PRIVATE'),false);assert.deepEqual(fake.calls,[['resources']]);
});

test('invalid resource counter types return a controlled error instead of payload data',async()=>{
  const fake=manager();fake.resources=()=>({browser_running:false,live_contexts:'SYNTHETIC_PRIVATE'});
  const response=await invoke(createServer(fake,secret),'/v1/resources',{method:'GET'});
  assert.equal(response.status,502);assert.equal(response.bytes.toString().includes('SYNTHETIC_PRIVATE'),false);
});
test('RPC key and cross-origin rejection happens before account work',async()=>{
  const fake=manager(),server=createServer(fake,secret);
  for(const headers of [{'x-parcel-browser-key':'wrong'},{'x-parcel-browser-key':''},{origin:'https://evil.example'}])assert.equal((await invoke(server,'/v1/accounts/synthetic/login',{headers})).status,401);
  assert.deepEqual(fake.calls,[]);
});
test('safe login/check/frame/input/sync routes use the exact isolated IDs',async()=>{
  const fake=manager(),server=createServer(fake,secret);
  assert.equal((await invoke(server,'/v1/accounts/synthetic/login')).status,200);
  assert.equal((await invoke(server,`/v1/auth/${challenge}/check`)).status,200);
  const frame=await invoke(server,`/v1/auth/${challenge}/frame`,{method:'GET'});assert.equal(frame.headers['content-type'],'image/png');assert.equal(frame.headers['cache-control'],'no-store');
  assert.equal((await invoke(server,`/v1/auth/${challenge}/input`,{value:{kind:'type',text:'SYNTHETIC_ONLY'}})).status,200);
  assert.equal((await invoke(server,'/v1/accounts/synthetic/sync',{value:{generation:3}})).status,200);assert.deepEqual(fake.calls.at(-1),['sync','synthetic',3]);
});
test('unknown auth URL and untrusted account identifier never reach manager',async()=>{
  const fake=manager(),server=createServer(fake,secret);
  for(const url of ['/v1/accounts/%2e%2e/login','/v1/accounts/a%2Fb/login','/v1/auth/too-short/check','/v1/accounts/synthetic/login?url=https://evil.example'])assert.ok((await invoke(server,url)).status>=400);
  assert.deepEqual(fake.calls,[]);
});
test('structured requests reject arbitrary navigation arguments and bad generations',async()=>{
  const fake=manager(),server=createServer(fake,secret);
  assert.equal((await invoke(server,'/v1/accounts/synthetic/login',{value:{url:'https://evil.example'}})).status,400);
  for(const value of [{generation:true},{generation:-1},{generation:2,selector:'#bad'}])assert.equal((await invoke(server,'/v1/accounts/synthetic/sync',{value})).status,400);
  assert.deepEqual(fake.calls,[]);
});
test('JSON type, size and syntax failures do not echo body data',async()=>{
  const fake=manager(),server=createServer(fake,secret);
  for(const options of [{headers:{'content-type':'text/plain'}},{raw:'SYNTHETIC_PRIVATE_NOT_JSON'},{value:[]},{raw:'x'.repeat(9000)}]){
    const response=await invoke(server,'/v1/accounts/synthetic/login',options);assert.ok(response.status>=400);assert.equal(response.bytes.toString().includes('SYNTHETIC_PRIVATE'),false);
  }
  assert.deepEqual(fake.calls,[]);
});
test('upstream exception text is replaced by a controlled error without credentials',async()=>{
  const fake=manager();fake.login=async()=>{throw new Error('Cookie=SYNTHETIC_SECRET_ONLY');};const response=await invoke(createServer(fake,secret),'/v1/accounts/synthetic/login');
  assert.equal(response.status,502);assert.equal(json(response).kind,'upstream_error');assert.equal(response.bytes.toString().includes('SYNTHETIC_SECRET_ONLY'),false);
});
test('known authentication/verification errors preserve explicit safe categories',async()=>{
  for(const [kind,status]of [['auth_expired',401],['verification_required',409],['stale_generation',409],['rate_limited',429]]){
    const fake=manager();fake.sync=async()=>{throw new WorkerError(kind,'合成受控提示',status);};const response=await invoke(createServer(fake,secret),'/v1/accounts/synthetic/sync',{value:{generation:1}});
    assert.equal(response.status,status);assert.equal(json(response).kind,kind);
  }
});
test('private official QR route returns untouched PNG with no-store and never navigates or types',async()=>{
  const fake=manager(),server=createServer(fake,secret),response=await invoke(server,`/v1/auth/${challenge}/qr`,{method:'GET'});
  assert.equal(response.status,200);assert.equal(response.headers['content-type'],'image/png');assert.equal(response.headers['cache-control'],'no-store');
  assert.deepEqual(response.bytes,Buffer.from([137,80,78,71,13,10,26,10]));assert.deepEqual(fake.calls,[['qr',challenge]]);
});
test('QR readiness, expiry and verification errors preserve their typed statuses without a placeholder image',async()=>{
  for(const [kind,status]of [['incomplete',409],['expired',410],['verification_required',409]]){
    const fake=manager();fake.qrFrame=async()=>{throw new WorkerError(kind,'合成二维码尚未就绪',status);};
    const response=await invoke(createServer(fake,secret),`/v1/auth/${challenge}/qr`,{method:'GET'});
    assert.equal(response.status,status);assert.equal(json(response).kind,kind);assert.match(response.headers['content-type'],/^application\/json/);
  }
});
test('QR route requires the private RPC key and a valid challenge with no query or mutation method',async()=>{
  const fake=manager(),server=createServer(fake,secret);
  for(const options of [{headers:{'x-parcel-browser-key':''}},{headers:{origin:'https://example.invalid'}}]){
    assert.equal((await invoke(server,`/v1/auth/${challenge}/qr`,{method:'GET',...options})).status,401);
  }
  for(const [url,method]of [[`/v1/auth/${challenge}/qr?url=https://example.invalid`,'GET'],['/v1/auth/invalid/qr','GET'],[`/v1/auth/${challenge}/qr`,'POST']]){
    assert.ok((await invoke(server,url,{method})).status>=400);
  }
  assert.deepEqual(fake.calls,[]);
});

test('PDD cached diagnostics require private auth and invoke no account/query/login operations',async()=>{
  const fake=manager();fake.diagnostic=id=>{fake.calls.push(['diagnostic',id]);return {schema_version:1,orders_count:2};};
  const server=createServer(fake,secret);
  for(const headers of [{'x-parcel-browser-key':''},{origin:'https://evil.example'}]){
    assert.equal((await invoke(server,'/v1/accounts/synthetic/diagnostic',{method:'GET',headers})).status,401);
  }
  for(const [url,method] of [['/v1/accounts/synthetic/diagnostic?extra=value','GET'],['/v1/accounts/%2e%2e/diagnostic','GET'],['/v1/accounts/synthetic/diagnostic','POST']]){
    assert.ok((await invoke(server,url,{method})).status>=400);
  }
  assert.deepEqual(fake.calls,[]);
  const response=await invoke(server,'/v1/accounts/synthetic/diagnostic',{method:'GET'});
  assert.equal(response.status,200);assert.equal(response.headers['cache-control'],'no-store');
  assert.deepEqual(json(response),{schema_version:1,orders_count:2});assert.deepEqual(fake.calls,[['diagnostic','synthetic']]);
});

test('PDD unavailable cache and unexpected diagnostic failures expose only controlled text',async()=>{
  const fake=manager();fake.diagnostic=()=>{throw new WorkerError('not_available','尚无正常查询诊断缓存',404);};
  assert.equal((await invoke(createServer(fake,secret),'/v1/accounts/synthetic/diagnostic',{method:'GET'})).status,404);
  fake.diagnostic=()=>{throw new Error('SYNTHETIC_PRIVATE_CREDENTIAL');};
  const response=await invoke(createServer(fake,secret),'/v1/accounts/synthetic/diagnostic',{method:'GET'});
  assert.equal(response.status,502);assert.equal(response.bytes.toString().includes('SYNTHETIC_PRIVATE_CREDENTIAL'),false);
});

test('identity preparation, destination commit and finish are bounded private routes with no arbitrary fields',async()=>{
  const fake=manager(),server=createServer(fake,secret),base=`/v1/auth/${challenge}`;
  for(const action of ['check','commit','finish'])for(const headers of [{'x-parcel-browser-key':''},{origin:'https://example.invalid'}]){
    assert.equal((await invoke(server,base+'/'+action,{headers,value:action==='commit'?{destination_account_id:'synthetic-new'}:{prepare:true}})).status,401);
  }
  for(const value of [{prepare:false},{prepare:1},{prepare:'true'},{prepare:true,cookie:'SYNTHETIC_SECRET'}])assert.equal((await invoke(server,base+'/check',{value})).status,400);
  for(const value of [{},{destination_account_id:'../bad'},{destination_account_id:true},{destination_account_id:'synthetic-new',generation:0}])assert.equal((await invoke(server,base+'/commit',{value})).status,400);
  assert.equal((await invoke(server,base+'/finish',{value:{cookie:'SYNTHETIC_SECRET'}})).status,400);
  assert.equal((await invoke(server,base+'/commit?ignored=1',{value:{destination_account_id:'synthetic-new'}})).status,400);
  assert.deepEqual(fake.calls,[]);
  assert.equal((await invoke(server,base+'/check',{value:{prepare:true}})).status,200);
  assert.equal((await invoke(server,base+'/commit',{value:{destination_account_id:'synthetic-new'}})).status,200);
  assert.equal((await invoke(server,base+'/finish')).status,200);
  assert.deepEqual(fake.calls,[['check',challenge,{prepare:true}],['commit',challenge,{destination_account_id:'synthetic-new'}],['finish',challenge]]);
});
