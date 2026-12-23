import http from 'node:http';
import { pathToFileURL } from 'node:url';
import { WorkerError, EncryptedProfiles, rpcSecret, authenticated, accountId, generation } from './core.mjs';
import { AssistantPreviewAccounts } from './assistant-preview.mjs';
import { readAssistantWaybill } from './assistant-waybill.mjs';
import { JDAuthManager } from './jd-browser.mjs';

async function body(request,limit=8192){
  if(!/^application\/json(?:\s*;|$)/i.test(request.headers['content-type']||''))throw new WorkerError('invalid_input','请求必须使用 JSON。',415);
  const pieces=[];let size=0;
  for await(const piece of request){size+=piece.length;if(size>limit)throw new WorkerError('invalid_input','请求内容超过上限。',413);pieces.push(piece);}
  let value;try{value=JSON.parse(Buffer.concat(pieces).toString('utf8')||'{}');}catch{throw new WorkerError('invalid_input','JSON 请求格式无效。',400);}
  if(!value||typeof value!=='object'||Array.isArray(value))throw new WorkerError('invalid_input','请求必须是 JSON 对象。',400);
  return value;
}
function onlyKeys(value,keys){if(Object.keys(value).some(key=>!keys.includes(key)))throw new WorkerError('invalid_input','请求包含不支持的字段。',400);}
function resourceSnapshot(manager,jdManager){
  const raw={...manager.resources(),...jdManager?.resources?.()},result={};
  if(typeof raw.browser_running!=='boolean')throw new WorkerError('upstream_error','浏览器资源状态暂不可用。');
  result.browser_running=raw.browser_running;
  for(const key of ['live_contexts','max_live_contexts','idle_shutdown_ms','pdd_saved_accounts_loaded','pdd_active_login_challenges','pdd_diagnostics_cached','jd_active_login_challenges','jd_active_order_checks']){
    const value=raw[key]??0;
    if(!Number.isSafeInteger(value)||value<0||value>3600000)throw new WorkerError('upstream_error','浏览器资源状态暂不可用。');
    result[key]=value;
  }
  return result;
}
function send(response,status,value,type='application/json; charset=utf-8'){
  const bytes=Buffer.isBuffer(value)?value:Buffer.from(JSON.stringify(value));
  if(bytes.length>20_000_000)throw new WorkerError('incomplete','采集响应超过大小上限，请缩小查询范围。',502);
  response.writeHead(status,{'content-type':type,'cache-control':'no-store','x-content-type-options':'nosniff','content-length':bytes.length});response.end(bytes);
}
export function createServer(manager,key,jdManager=null){
  const server=http.createServer(async(request,response)=>{
    try{
      const url=new URL(request.url,'http://internal.invalid');
      if(request.method==='GET'&&url.pathname==='/healthz'){send(response,200,{ok:true});return;}
      if(request.headers.origin||!authenticated(request.headers['x-parcel-browser-key'],key))throw new WorkerError('unauthorized','worker 请求未获授权。',401);
      if(url.search)throw new WorkerError('invalid_input','接口不接受查询参数。',400);
      if(request.method==='GET'&&url.pathname==='/v1/resources'){
        send(response,200,resourceSnapshot(manager,jdManager));return;
      }
      let match;
      if(jdManager&&request.method==='POST'&&url.pathname==='/v1/jd/orders/verify-empty'){
        const input=await body(request,40000);onlyKeys(input,['cookie','scope']);send(response,200,await jdManager.verifyEmpty(input));return;
      }
      if(jdManager&&request.method==='POST'&&url.pathname==='/v1/jd/auth/start'){
        const input=await body(request);onlyKeys(input,['account_id']);send(response,200,await jdManager.start(accountId(input.account_id)));return;
      }
      if(jdManager&&(match=url.pathname.match(/^\/v1\/jd\/auth\/([0-9a-f]{48})\/(frame|qr|input|poll|ack|diagnostic)$/))){
        const [,id,action]=match;
        if(request.method==='GET'&&action==='diagnostic'){send(response,200,jdManager.diagnostic(id));return;}
        if(request.method==='GET'&&(action==='frame'||action==='qr')){send(response,200,await jdManager[action](id),'image/png');return;}
        if(request.method==='POST'&&['input','poll','ack'].includes(action)){
          const input=await body(request);
          if(action==='input'){send(response,200,await jdManager.input(id,input));return;}
          onlyKeys(input,action==='ack'?['export_id']:[]);
          send(response,200,action==='ack'?await jdManager.ack(id,input.export_id):await jdManager.poll(id));return;
        }
      }
      if(request.method==='POST'&&(match=url.pathname.match(/^\/v1\/accounts\/([^/]+)\/login$/))){
        const id=accountId(match[1]),input=await body(request);onlyKeys(input,[]);send(response,200,await manager.login(id));return;
      }
      if(request.method==='GET'&&(match=url.pathname.match(/^\/v1\/accounts\/([^/]+)\/diagnostic$/))){
        send(response,200,manager.diagnostic(accountId(match[1])));return;
      }
      if(request.method==='POST'&&(match=url.pathname.match(/^\/v1\/accounts\/([^/]+)\/assistant-sync$/))){
        if(Object.hasOwn(request.headers,'origin'))throw new WorkerError('unauthorized','助手接口不接受浏览器 Origin。',401);
        const id=accountId(match[1]),input=await body(request);onlyKeys(input,['generation']);send(response,200,await manager.assistantSync(id,generation(input.generation)));return;
      }
      if(request.method==='POST'&&(match=url.pathname.match(/^\/v1\/accounts\/([^/]+)\/assistant-waybill$/))){
        const input=await body(request);onlyKeys(input,['generation','tracking_number','carrier_ref']);
        send(response,200,await readAssistantWaybill(manager,accountId(match[1]),input.generation,input.tracking_number,input.carrier_ref));return;
      }
      if(request.method==='POST'&&(match=url.pathname.match(/^\/v1\/accounts\/([^/]+)\/sync$/))){
        const id=accountId(match[1]),input=await body(request);onlyKeys(input,['generation']);send(response,200,await manager.sync(id,generation(input.generation)));return;
      }
      if(request.method==='GET'&&(match=url.pathname.match(/^\/v1\/auth\/([0-9a-f]{48})\/frame$/))){send(response,200,await manager.frame(match[1]),'image/png');return;}
      if(request.method==='GET'&&(match=url.pathname.match(/^\/v1\/auth\/([0-9a-f]{48})\/qr$/))){send(response,200,await manager.qrFrame(match[1]),'image/png');return;}
      if(request.method==='POST'&&(match=url.pathname.match(/^\/v1\/auth\/([0-9a-f]{48})\/input$/))){send(response,200,await manager.input(match[1],await body(request)));return;}
      if(request.method==='POST'&&(match=url.pathname.match(/^\/v1\/auth\/([0-9a-f]{48})\/check$/))){
        const input=await body(request);onlyKeys(input,['prepare']);
        if(Object.hasOwn(input,'prepare')&&input.prepare!==true)throw new WorkerError('invalid_input','账号识别参数无效。',400);
        send(response,200,await manager.check(match[1],input));return;
      }
      if(request.method==='POST'&&(match=url.pathname.match(/^\/v1\/auth\/([0-9a-f]{48})\/commit$/))){
        const input=await body(request);onlyKeys(input,['destination_account_id']);
        send(response,200,await manager.commit(match[1],{destination_account_id:accountId(input.destination_account_id)}));return;
      }
      if(request.method==='POST'&&(match=url.pathname.match(/^\/v1\/auth\/([0-9a-f]{48})\/finish$/))){const input=await body(request);onlyKeys(input,[]);send(response,200,await manager.finish(match[1]));return;}
      throw new WorkerError('not_found','接口不存在。',404);
    }catch(error){
      if(response.headersSent){response.end();return;}
      // Never echo browser exceptions, request bodies, URLs or account data.
      const safe=error instanceof WorkerError?error:new WorkerError('upstream_error','浏览器操作未完成，原有会话与记录已保留。');
      send(response,safe.status,{kind:safe.kind,message:safe.message});
    }
  });
  server.headersTimeout=10000;server.requestTimeout=120000;server.keepAliveTimeout=5000;server.maxHeadersCount=40;
  return server;
}
export async function start(){
  const port=Number(process.env.BROWSER_WORKER_PORT||18767);
  if(!Number.isSafeInteger(port)||port<1||port>65535)throw new WorkerError('config','worker 端口配置无效。',500);
  const key=await rpcSecret(process.env.BROWSER_CONTROL_DIR||'/control'),profiles=await EncryptedProfiles.open(process.env.BROWSER_PROFILE_DIR||'/profiles');
  const manager=new AssistantPreviewAccounts(profiles),jdManager=new JDAuthManager({engine:()=>manager.engine()}),server=createServer(manager,key,jdManager);
  const maintenance=setInterval(()=>{manager.cleanup().catch(()=>{});jdManager.cleanup().catch(()=>{});},15000);maintenance.unref();
  await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(port,'0.0.0.0',resolve);});
  // Static status only; no addresses, headers, tokens or account identifiers.
  process.stdout.write('Browser worker ready.\n');
  let stopping=false;
  const close=async()=>{if(stopping)return;stopping=true;clearInterval(maintenance);server.close();await jdManager.close();await manager.close();};
  process.once('SIGTERM',()=>close().finally(()=>process.exit(0)));process.once('SIGINT',()=>close().finally(()=>process.exit(0)));
  return {server,manager,jdManager,close};
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href)start().catch(()=>{process.stderr.write('Browser worker startup failed; check private volume permissions and installation.\n');process.exitCode=1;});
