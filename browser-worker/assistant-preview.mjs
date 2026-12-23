import { BrowserAccounts, serial } from './browser.mjs';
import { WorkerError, generation, responseFailure, OFFICIAL_ORIGIN } from './core.mjs';
import { recordBlocked,diagnosticSnapshot,inspectInitialShape,ERROR_NAMES } from './preview-diagnostics.mjs';
import { readAssistantSSR,safeSSRDocuments } from './assistant-ssr.mjs';
import { paginateReceive,safeReceivePagination } from './assistant-pagination.mjs';

export const PREVIEW_PAGES=Object.freeze([
  OFFICIAL_ORIGIN+'/psnl_goods_help.html?_t_module_name=assistant_search&refer_scene=express_box',
  OFFICIAL_ORIGIN+'/psnl_goods_help.html?_t_module_name=assistant_pickup&refer_scene=assistant_search',
]);
const POST_PATHS=new Map([
  ['/api/apoc/express/detail','phones'],
  ['/api/express_trackbox/list/tab','tabs'],
  ['/api/express_trackbox/list','list'],
  ['/api/express_trackbox/list/cabinet/package','pickup'],
]);
const API_HOSTS=new Set(['mobile.yangkeduo.com','api.pinduoduo.com']);
const ASSET_HOSTS=new Set(['static.pddpic.com','promotion.pddpic.com','funimg.pddpic.com','commimg.pddpic.com','images.pinduoduo.com','pfile.pddpic.com']);
const SCALARS=new Set(['string','number','boolean']);
const MAX_BODY=2_000_000,MAX_ENTRIES=24,MAX_ROWS=300;
const controlled=(kind,message,status=502)=>new WorkerError(kind,message,status);
const timeoutError=()=>controlled('incomplete','官方只读预览超时；原有授权和包裹记录未变更。',504);
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
function bounded(promise,ms){let timer;return Promise.race([promise,new Promise((_,reject)=>{timer=setTimeout(()=>reject(timeoutError()),ms);})]).finally(()=>clearTimeout(timer));}
function plain(value){return value!==null&&typeof value==='object'&&!Array.isArray(value)&&[Object.prototype,null].includes(Object.getPrototypeOf(value));}
function safeURL(value){
  if(typeof value!=='string'||/[\\\u0000-\u0020]|%(?:2f|5c|2e)|\/\.{1,2}(?:\/|$|\?)/i.test(value)||/^https:\/\/[^/]*:/i.test(value))return null;
  try{const u=new URL(value);return u.protocol==='https:'&&!u.username&&!u.password&&!u.port&&!u.hash?u:null;}catch{return null;}
}
export function classifyPreviewAPI(value,method){
  const u=safeURL(value);if(!u||!API_HOSTS.has(u.hostname)||u.search)return null;
  let path=u.pathname;
  if(path.startsWith('/proxy/api/api/'))path=path.slice('/proxy/api'.length);
  if(method==='POST'&&POST_PATHS.has(path))return {kind:POST_PATHS.get(path),path};
  // No user-info GET has been confirmed in the frozen worker. Deliberately
  // absent rather than guessing a new private endpoint or reading cookies.
  return null;
}
// Classify only a DENIED official document before the stricter full URL
// request allowlist rejects an encoded return URL in its query. This never
// permits forwarding a login/verification request or interprets its query.
function deniedOfficialDocument(value,method,type){
  if(method!=='GET'||type!=='document'||typeof value!=='string'||/[\\\u0000-\u0020\u007f]/.test(value))return null;
  const raw=value.match(/^https:\/\/([^/?#]+)(\/[^?#]*)(?:\?[^#]*)?$/i);
  if(!raw||raw[1].toLowerCase()!=='mobile.yangkeduo.com'||/%|\/\.{1,2}(?:\/|$)/.test(raw[2]))return null;
  let url;try{url=new URL(value);}catch{return null;}
  if(url.origin!==OFFICIAL_ORIGIN||url.username||url.password||url.port||url.hash||url.pathname!==raw[2])return null;
  const reason=/login_verification|captcha|verification/i.test(raw[2])?'verification_required':/login|passport|oauth/i.test(raw[2])?'auth_expired':null;
  return reason?{allow:false,reason}:null;
}
export function previewRequestPolicy(value,method,type='fetch'){
  const denied=deniedOfficialDocument(value,method,type);if(denied)return denied;
  const u=safeURL(value);if(!u)return {allow:false,reason:'blocked'};
  const endpoint=classifyPreviewAPI(value,method);if(endpoint)return {allow:true,endpoint};
  if(method!=='GET')return {allow:false,reason:/login|captcha|francis\/mobile\/code/i.test(u.pathname)?'verification_required':'blocked'};
  if(type==='document'){
    if(PREVIEW_PAGES.includes(u.href))return {allow:true};
    const reason=/login_verification|captcha|verification/i.test(u.pathname)?'verification_required':/login|passport|oauth/i.test(u.pathname)?'auth_expired':/agreement|terms/i.test(u.pathname+u.search)?'terms_required':'blocked_navigation';
    return {allow:false,reason};
  }
  if(ASSET_HOSTS.has(u.hostname)&&['script','stylesheet','image','font'].includes(type)){
    const ext=type==='script'?/\.js$/:type==='stylesheet'?/\.css$/:type==='font'?/\.(?:woff2?|ttf|otf)$/:/\.(?:png|jpe?g|gif|webp|svg|avif)(?:\.slim\.(?:png|jpe?g|gif|webp))?$/;
    if(ext.test(u.pathname))return {allow:true};
  }
  return {allow:false,reason:'blocked'};
}
export function validPreviewPost(kind,input){
  if(!plain(input))return false;
  const keys={phones:['box_popup_service','entry_source','msg_id'],tabs:['contain_mail_order'],list:['offset','count','channel','entry_source','status_type','query_type','mail_order_status','anti_content'],pickup:['entry_source']}[kind];
  if(!keys||Object.keys(input).some(key=>!keys.includes(key)))return false;
  if(kind==='phones')return input.box_popup_service==='express_assistant'&&[8,9].includes(input.entry_source)&&(!Object.hasOwn(input,'msg_id')||input.msg_id===''||typeof input.msg_id==='string'&&/^[A-Za-z0-9_-]{1,100}$/.test(input.msg_id));
  if(kind==='tabs')return input.contain_mail_order===true;
  if(kind==='pickup')return Number.isSafeInteger(input.entry_source)&&input.entry_source>=0&&input.entry_source<=100;
  if(!Number.isSafeInteger(input.offset)||input.offset<0||input.offset>3000||!Number.isSafeInteger(input.count)||input.count<1||input.count>100||![0,1].includes(input.query_type))return false;
  if(Object.hasOwn(input,'anti_content')&&(typeof input.anti_content!=='string'||input.anti_content.length>32000))return false;
  if(Object.hasOwn(input,'channel')&&!['number','string'].includes(typeof input.channel))return false;
  if(Object.hasOwn(input,'entry_source')&&!['number','string'].includes(typeof input.entry_source))return false;
  return input.query_type===0?Number.isSafeInteger(input.status_type)&&input.status_type>=0&&input.status_type<=1000&&!Object.hasOwn(input,'mail_order_status'):typeof input.mail_order_status==='string'&&/^[A-Za-z0-9_]{1,40}$/.test(input.mail_order_status)&&!Object.hasOwn(input,'status_type');
}
function scalar(value,max=160){
  if(!SCALARS.has(typeof value)||typeof value==='number'&&!Number.isFinite(value))return undefined;
  if(typeof value==='string'&&(value.length>max||/[\u0000-\u001f\u007f]|(?:https?:\/\/|(?:access[_-]?token|cookie|authorization|localstorage|sessionstorage)\s*[:=])/i.test(value)))return undefined;
  return value;
}
function pick(value,keys){
  if(!plain(value))throw controlled('schema','官方预览业务结构无法确认，未当作空列表。');
  const out={};for(const key of keys){const item=scalar(value[key]);if(item!==undefined)out[key]=item;}return out;
}
function rows(value,mapper){
  if(!Array.isArray(value)||value.length>MAX_ROWS)throw controlled('incomplete','官方预览清单格式或数量超出边界，未声称完整。');
  return value.map(item=>mapper(item));
}
function phone(value){
  const out=pick(value,['alias','mobile_id','mobile_type','is_main','is_self']);
  for(const key of ['mask_mobile','masked_mobile','mobile_mask','mobile']){
    const item=value[key];if(typeof item==='string'&&/^\d{0,3}\*{3,8}\d{0,4}$/.test(item)){out.phone_masked=item;break;}
  }
  if(typeof out.alias==='string')out.alias=out.alias.replace(/1[3-9]\d{9}/g,item=>item.slice(0,3)+'****'+item.slice(-4));
  if(!Object.keys(out).length)throw controlled('schema','官方绑定号码条目结构无法确认。');
  return out;
}
function privateStation(value){
  if(!plain(value))return undefined;const out={};for(const key of ['company_name','address']){const v=scalar(value[key],300);if(typeof v==='string')out[key]=v;}return Object.keys(out).length?out:undefined;
}
function packet(value,depth=0,options={}){
  if(depth>1)throw controlled('schema','官方预览包裹层级超出范围。');
  const out=pick(value,['order_sn','shipping_id','tracking_number','shipping_name','status_type','status_type_desc','source_type','source_type_desc','mail_status','status','pick_code','send_code','count']);
  // Preserve only a native numeric representation; do not map it to collected.
  if(Number.isSafeInteger(value.pickup_status)||typeof value.pickup_status==='string'&&/^[0-9]{1,3}$/.test(value.pickup_status))out.pickup_status=value.pickup_status;
  if(options.includeBusinessText&&typeof value.thumbnail_url==='string'&&value.thumbnail_url.length<=2048){try{const u=new URL(value.thumbnail_url);if(u.protocol==='https:'&&!u.username&&!u.password&&!u.port&&!u.hash&&['img.pddpic.com','commimg.pddpic.com','funimg.pddpic.com','images.pinduoduo.com'].includes(u.hostname)&&!/[\u0000-\u0020\u007f\\]/.test(value.thumbnail_url)&&!/(?:token|cookie|authorization|session)=/i.test(u.search))out.thumbnail_url=u.href;}catch{}}
  if(options.includeBusinessText)for(const key of ['track_desc','package_desc']){const v=scalar(value[key],300);if(value[key]!=null&&(typeof value[key]!=='string'||typeof v!=='string'))throw controlled('schema','官方物流原文超出已确认文本范围，已保留上次记录。');if(typeof v==='string')out[key]=v;}
  if(options.includePrivateStation){const site=privateStation(options.stationValue||value.station);if(site)out.station=site;}
  if(value.order_list!==undefined)out.order_list=rows(value.order_list,item=>pick(item,['order_sn']));
  // Nested combinations are finite and deliberately exclude goods, addresses,
  // contacts, arbitrary dictionaries, URLs and all credential-shaped fields.
  if(value.combine_list!==undefined)out.combine_list=rows(value.combine_list,item=>packet(item,depth+1,options));
  if(!['order_sn','shipping_id','tracking_number','pick_code','send_code','combine_list'].some(key=>Object.hasOwn(out,key)))throw controlled('schema','官方包裹条目缺少已确认标识结构。');
  return out;
}
function previewFailure(status,body){
  const candidates=[body,body?.result,body?.data].filter(plain);
  if(candidates.some(item=>[item.error_code,item.errorCode,item.code].some(value=>String(value)==='43058')))return controlled('auth_expired','官方服务要求重新登录，本预览没有启动登录。',401);
  return responseFailure(status,body);
}
export function sanitizePreviewBody(kind,body,options={}){
  if(!plain(body))throw controlled('schema','官方预览未返回 JSON 业务对象，未当作空列表。');
  if(kind==='phones'){
    if(!Array.isArray(body.new_binding_list))throw controlled('schema','官方未返回可核对的绑定号码清单。');
    return {new_binding_list:rows(body.new_binding_list,phone)};
  }
  if(!plain(body.result))throw controlled('schema','官方预览缺少明确业务结果。');
  const r=body.result;
  if(kind==='tabs'){
    if(!Array.isArray(r.status_tab_list)||!Array.isArray(r.mail_tab_list))throw controlled('schema','官方未返回完整的寄收件分类结构。');
    const out={status_tab_list:rows(r.status_tab_list,item=>pick(item,['status_type','count','name','status_type_desc'])),mail_tab_list:rows(r.mail_tab_list,item=>pick(item,['status','count','name']))};
    for(const key of ['in_cabinet_count','in_mail_count']){const v=scalar(r[key]);if(v!==undefined)out[key]=v;}return out;
  }
  if(kind==='list'){
    const out={};for(const key of ['track_info_list','mail_order_list'])if(r[key]!==undefined)out[key]=rows(r[key],row=>packet(row,0,options));
    if(!Object.keys(out).length)throw controlled('schema','官方未返回可核对的寄收件清单。');return out;
  }
  if(kind==='pickup'){
    if(!Number.isSafeInteger(r.count)||r.count<0||!Array.isArray(r.combine_list))throw controlled('schema','官方未返回明确的待取包裹结构。');
    let parcels=r.combine_list;
    if(parcels.some(item=>plain(item)&&Object.hasOwn(item,'combine_track_list'))){
      if(parcels.length>32||parcels.some(item=>!plain(item)||!Array.isArray(item.combine_track_list)))throw controlled('schema','官方待取站点分组结构无法确认。');
      const flattened=parcels.flatMap(group=>rows(group.combine_track_list,item=>packet(item,0,{...options,stationValue:group})));
      if(flattened.length>MAX_ROWS)throw controlled('incomplete','官方待取包裹超过本次范围。');
      return {count:r.count,combine_list:flattened};
    }
    // Station grouping is removed before the finite packet depth check.
    return {count:r.count,combine_list:rows(parcels,row=>packet(row,0,options))};
  }
  throw controlled('schema','不支持的官方预览结构。');
}
export async function inspectPreviewPage(page,{fullBody=false}={}){
  const state=await bounded(page.evaluate(({fullBody=false}={})=>{
    // Visible blockers only. No Cookie/localStorage/sessionStorage/rawData read.
    const visible=el=>{const r=el.getBoundingClientRect(),s=getComputedStyle(el);return r.width>0&&r.height>0&&s.display!=='none'&&s.visibility!=='hidden';};
    const dialogs=[...document.querySelectorAll('[role="dialog"],.am-modal,.ui-dialog,.pb-dialog,.pdd-dialog')].filter(visible);
    const text=dialogs.map(el=>el.innerText||'').join('\n').slice(0,6000);
    const bodyText=fullBody?(document.body?.innerText||''):text;
    const inputs=[...document.querySelectorAll('input')].filter(visible);
    return {login:inputs.some(el=>el.type==='password')||/请先登录|登录已失效|登录后查看|登录后可查看/.test(bodyText),
      verification:inputs.some(el=>/验证码/.test(el.placeholder||''))||/请完成验证|安全验证|滑动验证|请输入验证码/.test(bodyText),
      terms:fullBody&&/请(?:先)?(?:同意|接受|阅读并同意).{0,30}(?:服务条款|服务协议|隐私政策)/.test(bodyText)||/同意|接受/.test(text)&&/服务条款|服务协议|隐私政策/.test(text)&&dialogs.some(el=>el.querySelector('input[type="checkbox"],[role="checkbox"],.agreement,.agreement-wrap,.disagree')||[...el.querySelectorAll('button,[role="button"],.btn')].some(button=>/^(?:同意|接受)(?:并继续|并使用|继续|协议)?$/.test((button.innerText||'').trim())))};
  },{fullBody}),1500);
  if(state?.verification)throw controlled('verification_required','请先由账号本人完成官方验证，本预览没有操作验证码。',409);
  if(state?.login)throw controlled('auth_expired','官方页面要求登录，本预览没有启动新的登录。',401);
  if(state?.terms)throw controlled('terms_required','官方页面要求确认服务条款，请由用户在官方入口处理。',409);
}
export function trustedAssistantBusiness(entries,ssr,documents){
  // A successful exact requireLogin assistant document + non-default sanitized
  // user business SSR is equivalent to the old trusted shopping-list renewal
  // evidence. It does not identify the principal or verify any phone number.
  const trustedPages=new Set(ssr.filter(s=>s.status==='available').map(s=>s.page));
  const phones=entries.some(e=>e.source==='ssr'&&e.kind==='phones'&&e.data?.new_binding_list?.length>0&&trustedPages.has(e.page)&&documents.has(PREVIEW_PAGES[e.page==='pickup'?1:0]));
  const business=entries.some(e=>e.source==='ssr'&&['list','pickup'].includes(e.kind)&&trustedPages.has(e.page)&&documents.has(PREVIEW_PAGES[e.page==='pickup'?1:0]));
  return phones&&business;
}
export function assistantCoverage(entries,ssr,pagination=null){
  const pickup=entries.filter(e=>e.kind==='pickup'),receive=entries.filter(e=>e.kind==='list'&&Array.isArray(e.data?.track_info_list));
  const latest=pickup.at(-1),rows=latest?.data?.combine_list;
  const pickupMeta=ssr.find(s=>s.page==='pickup');
  // shipping_id identifies a carrier, not a parcel. It cannot establish
  // unique inventory membership by itself. Main additionally requires a WB.
  const parcelKey=row=>{for(const key of ['tracking_number','order_sn'])if(typeof row?.[key]==='string'&&row[key].trim())return key+':'+row[key].trim();return null;};
  const validRows=value=>Array.isArray(value)&&value.every(row=>parcelKey(row)!==null);
  const latestSSR=pickup.filter(e=>e.source==='ssr'&&e.page==='pickup').at(-1);
  const keys=value=>value.map(parcelKey).sort().join('\u0000');
  const consistent=!!latest&&pickup.every(e=>Number.isSafeInteger(e.data.count)&&e.data.count>=0&&validRows(e.data.combine_list)&&e.data.count===e.data.combine_list.length&&new Set(e.data.combine_list.map(parcelKey)).size===e.data.combine_list.length)
    &&!!latestSSR&&pickup.every(e=>e.data.count===latestSSR.data.count&&keys(e.data.combine_list)===keys(latestSSR.data.combine_list));
  const explicit=!!latestSSR&&pickupMeta?.status==='available'&&pickupMeta.pickup_count_matches===true;
  return {receive:{complete:false,status:receive.length?'partial':'unobserved',reason:pagination?'bounded_pagination':'first_screen_only',rows_observed:receive.reduce((n,e)=>n+e.data.track_info_list.length,0),...(pagination?{pagination}: {})},pickup:{complete:consistent&&explicit,status:!latest?'unobserved':consistent&&explicit?'complete':'partial',reason:!latest?'not_observed':consistent&&explicit?'explicit_count_match':'count_or_schema_unconfirmed',server_count:latest?.data?.count??null,rows_observed:rows?.length??0}};
}
export class AssistantPreviewAccounts extends BrowserAccounts {
  constructor(profiles,options={}){super(profiles,options);this.previewWait=options.previewWait??3500;this.previewBudget=options.previewBudget??16000;}
  async assistantPreview(id,version){return this.assistantRead(id,version,{mode:'preview'});}
  async assistantSync(id,version){return this.assistantRead(id,version,{mode:'sync'});}
  async assistantRead(id,version,options){
    generation(version);const account=await this.account(id);
    return serial(account,()=>this.readLocked(account,id,version,options));
  }
  // Called only under the inherited account serial lock. Never re-enters serial.
  async readLocked(account,id,version,{mode='preview'}={}){
      if(this.activeLogin.has(id))throw controlled('busy','该账号正在进行官方授权，请完成后再预览。',409);
      // Both methods re-read the encrypted profile inside the inherited
      // account lock rather than trusting a cached saved generation.
      const latest=await this.profiles.load(id);
      if(!latest)throw controlled('auth_expired','此账号尚无可读取的已有官方授权。',401);
      if(latest.account_id!==id)throw controlled('state_error','已有授权的账号标识无法确认。',500);
      generation(latest.generation);
      if(version!==latest.generation)throw controlled('stale_generation','浏览器会话版本已变化，请使用当前授权。',409);
      account.generation=latest.generation;account.savedProfile=latest;account.metadata=latest.metadata;account.verified=true;
      let context=null,page=null,detach=()=>{},routeHandler=null,outgoingError=null,outgoingResult=null;
      const productionProjection={includePrivateStation:mode==='sync',includeBusinessText:mode==='sync'};
      const capture={receiveFailure:null,paginationPhase:false,paginationEpoch:null,pagination:null,entries:[],pending:new Set(),routing:new Set(),failure:null,blocked:0,closed:false,acceptingRequests:true,phase:'profile_loaded',apiSeen:{phones:0,tabs:0,list:0,pickup:0},blockedPaths:[],blockedOverflow:0,initialShapes:[],allowed:0,pageErrors:0,consoleErrors:0,requestFailed:0,errorNames:{},ssr:[],documents:new Set()};
      const fail=e=>{capture.failure??=e instanceof WorkerError?e:controlled('upstream_error','官方预览未完整完成，原有状态未改变。');};
      const end=Date.now()+this.previewBudget,remaining=()=>{const n=end-Date.now();if(n<=0)throw timeoutError();return n;};
      const receiveFail=(error,owned=false)=>{const kind=error instanceof WorkerError?error.kind:'network_error';if(owned&&!['auth_expired','verification_required','rate_limited','stale_generation'].includes(kind))capture.receiveFailure??=error;else fail(error);};
      const listener=(response,{receiveOwned=false,epoch=null}={})=>{
        const request=response.request(),endpoint=classifyPreviewAPI(response.url(),request.method());if(!endpoint||capture.closed||epoch&&!epoch.active)return;
        capture.apiSeen[endpoint.kind]++;
        const task=(async()=>{try{
          if(request.redirectedFrom?.())throw controlled('verification_required','官方查询发生重定向，请在官方入口核对授权。',409);
          if(response.status()>=300&&response.status()<400)throw controlled('verification_required','官方查询发生重定向，请核对授权。',409);
          if([401,424,429].includes(response.status()))throw previewFailure(response.status(),null);
          const bytes=await bounded(response.body(),Math.max(1,Math.min(3000,remaining(),epoch?epoch.deadline-Date.now()-200:Infinity)));if(epoch&&!epoch.active)return;if(bytes.length>MAX_BODY)throw controlled('incomplete','官方预览单次业务响应超过上限。');
          let value;try{value=JSON.parse(bytes.toString('utf8'));}catch{throw controlled('schema','官方查询返回非 JSON，未当作无包裹。');}
          const error=previewFailure(response.status(),value);if(error)throw error;
          const requestShape={};
          if(endpoint.kind==='list'){
            let input;try{input=request.postDataJSON();}catch{}
            if(!validPreviewPost('list',input)||!Array.isArray(value?.result?.[input.query_type===0?'track_info_list':'mail_order_list']))throw controlled('schema','官方寄收件响应与对应的只读请求不符。');
            Object.assign(requestShape,{query_type:input.query_type,offset:input.offset,count:input.count,...input.query_type===0?{status_type:input.status_type}:{}});
          }
          const data=sanitizePreviewBody(endpoint.kind,value,productionProjection);
          if(capture.entries.length>=MAX_ENTRIES)throw controlled('incomplete','官方预览响应数量超出本次边界。');
          if(!capture.closed&&(!epoch||epoch.active))capture.entries.push({kind:endpoint.kind,source:'network',...requestShape,data});
        }catch(e){if(!epoch||epoch.active)receiveFail(e,receiveOwned);}})();
        capture.pending.add(task);epoch?.tasks.add(task);task.finally(()=>{capture.pending.delete(task);epoch?.tasks.delete(task);});return task;
      };
      try{
        // A live shopping/login context may already have service workers.
        // restoreContext deliberately reuses those for its original callers;
        // this restricted reader must instead start with a fresh blocked one.
        const priorContext=account.context;
        if(priorContext){
          await this.releaseAccountContext(account,priorContext);
          if(this.lifecycle.failedClosures.has(priorContext)||account.context===priorContext)throw controlled('unavailable','原页面仍待资源回收，暂不启动助手查询。',503);
        }
        routeHandler=(route,request)=>{const owner=capture.paginationPhase?capture.paginationEpoch:null;const task=(async()=>{
          if(capture.closed||!capture.acceptingRequests)return route.abort('blockedbyclient');
          if(request.frame){try{if(request.frame().page()!==page){capture.blocked++;recordBlocked(capture,request.url(),request.method(),request.resourceType(),'cross_page');return route.abort('blockedbyclient');}}catch{capture.blocked++;recordBlocked(capture,request.url(),request.method(),request.resourceType(),'cross_page');return route.abort('blockedbyclient');}}
          // Forward the original official page request once, unchanged, with
          // redirects disabled. route.continue can follow a redirect before a
          // second routing decision, so it is deliberately never used here.
          const rule=previewRequestPolicy(request.url(),request.method(),request.resourceType());
          let paginationInput;try{paginationInput=request.postDataJSON();}catch{}
          const epoch=owner;
          const receiveOwned=!!epoch&&epoch.active&&rule.endpoint?.kind==='list'&&validPreviewPost('list',paginationInput)&&paginationInput.query_type===0;
          if(rule.allow){
            if(rule.endpoint){let input;try{input=request.postDataJSON();}catch{}
              if(!validPreviewPost(rule.endpoint.kind,input)){capture.blocked++;recordBlocked(capture,request.url(),request.method(),request.resourceType(),'post_schema');fail(controlled('schema','官方预览请求结构与已确认只读协议不符。'));return route.abort('blockedbyclient');}}
            capture.allowed++;
            try{
              const upstream=await route.fetch({maxRedirects:0,timeout:Math.max(1,Math.min(10000,remaining(),owner?owner.deadline-Date.now()-400:Infinity))});
              if(owner&&!owner.active)return route.abort('blockedbyclient');
              if(upstream.status()>=300&&upstream.status()<400){capture.blocked++;recordBlocked(capture,request.url(),request.method(),request.resourceType(),'verification_required');receiveFail(controlled('verification_required','官方页面或查询发生重定向，请由用户核对授权。',409),receiveOwned);return route.abort('blockedbyclient');}
              if(request.resourceType()==='document'){const error=previewFailure(upstream.status(),null);if(error){fail(error);return route.abort('blockedbyclient');}capture.documents.add(request.url());}
              // Read the already-fetched API response under this route's owned
              // promise, before fulfill. Browser response events can arrive after
              // routing resolves; owning the body read here makes final draining
              // a real boundary without issuing another request.
              if(rule.endpoint){await listener({request:()=>request,url:()=>request.url(),status:()=>upstream.status(),body:()=>upstream.body()},{receiveOwned,epoch:receiveOwned?epoch:null});if(capture.failure||receiveOwned&&(!epoch.active||capture.receiveFailure))return route.abort('blockedbyclient');}
              return await route.fulfill({response:upstream});
            }catch(e){if(!capture.closed&&(!owner||owner.active)){recordBlocked(capture,request.url(),request.method(),request.resourceType(),'forward_failed');receiveFail(e instanceof WorkerError?e:controlled('network_error','官方页面只读请求未完整完成。',504),!!owner);}return route.abort('blockedbyclient');}
          }
          capture.blocked++;
          recordBlocked(capture,request.url(),request.method(),request.resourceType(),rule.reason);
          if(rule.reason!=='blocked')fail(controlled(rule.reason,rule.reason==='auth_expired'?'官方页面要求登录，请由账号本人处理。':rule.reason==='terms_required'?'官方页面要求服务条款确认，本预览未接受条款。':'官方页面的授权或验证状态需要核对。',rule.reason==='auth_expired'?401:409));
          return route.abort('blockedbyclient');
        })();
        const safe=task.catch(e=>{if(!capture.closed&&(!owner||owner.active))fail(e);});capture.routing.add(safe);owner?.tasks.add(safe);
        safe.finally(()=>{capture.routing.delete(safe);owner?.tasks.delete(safe);});return safe;};
        const openContext=async()=>{
          await this.restoreContext(account,{serviceWorkers:'block'});context=account.context;page=account.page;capture.phase='context_ready';
          if(!context.route||!context.routeWebSocket)throw controlled('unavailable','候选运行环境不能严格限制页面网络，请先检查浏览器版本。',503);
          await context.routeWebSocket('**/*',socket=>{capture.blocked++;recordBlocked(capture,'','OTHER','other','websocket');socket.close();});
          await context.route('**/*',routeHandler);capture.phase='guard_installed';
          const ownContext=context,ownPage=page,popup=extra=>{if(extra!==ownPage)extra.close().catch(()=>{});};
          const pageError=error=>{capture.pageErrors++;const kind=ERROR_NAMES.includes(error?.name)?error.name:'OTHER';capture.errorNames[kind]=(capture.errorNames[kind]||0)+1;},consoleError=message=>{if(message.type?.()==='error')capture.consoleErrors++;},requestFailed=()=>{capture.requestFailed++;};
          ownContext.on('page',popup);ownContext.on('requestfailed',requestFailed);ownPage.on?.('pageerror',pageError);ownPage.on?.('console',consoleError);
          detach=()=>{ownContext.off('page',popup);ownContext.off('requestfailed',requestFailed);ownPage.off?.('pageerror',pageError);ownPage.off?.('console',consoleError);};
          capture.acceptingRequests=true;
        };
        await openContext();
        for(const target of PREVIEW_PAGES){
          const phase=target===PREVIEW_PAGES[0]?'search':'pickup';capture.phase=phase+'_navigation';
          try{await bounded(page.goto(target,{waitUntil:'domcontentloaded',timeout:Math.min(10000,remaining())}),Math.min(11000,remaining()));}
          catch(e){if(capture.failure)throw capture.failure;throw e instanceof WorkerError?e:controlled('network_error','官方只读页面未正常打开，原有状态未改变。',504);}
          const current=previewRequestPolicy(page.url(),'GET','document');if(!current.allow)throw controlled(current.reason==='blocked_navigation'?'verification_required':current.reason,'官方页面已离开只读入口，请核对登录或验证。',409);
          await inspectPreviewPage(page,{fullBody:mode==='sync'});
          capture.phase=phase+'_observing';
          // Observe only natural page loading; no click, scroll, input, fetch,
          // signature reconstruction, checkbox acceptance or bridge injection.
          await sleep(Math.min(this.previewWait,remaining()));
          while(capture.pending.size||capture.routing.size)await bounded(Promise.allSettled([...capture.pending,...capture.routing]),Math.min(3500,remaining()));
          await inspectPreviewPage(page,{fullBody:mode==='sync'});
          // Structural diagnostics are not authenticated personal identity evidence.
          try{capture.initialShapes.push({page:phase,...await bounded(inspectInitialShape(page),Math.min(1500,remaining()))});}catch{/* A missing shape is diagnostic absence, never successful empty data. */}
          const observed=await bounded(readAssistantSSR(page,productionProjection),Math.min(1500,remaining()));capture.ssr=safeSSRDocuments([...capture.ssr,observed.meta]);
          for(const item of observed.payloads){
            const data=sanitizePreviewBody(item.kind,item.body,productionProjection);
            if(capture.entries.length>=MAX_ENTRIES)throw controlled('incomplete','首屏SSR业务响应达到本轮上限。');
            capture.entries.push({kind:item.kind,source:'ssr',page:phase,...item.kind==='list'?{query_type:item.query_type,...['offset','count','status_type'].reduce((out,key)=>{if(Number.isSafeInteger(item[key]))out[key]=item[key];return out;},{})}:{},data});
          }
          if(observed.failure_kind)throw controlled(observed.failure_kind,'官方助手初始业务响应要求核对授权或结构。',observed.failure_kind==='auth_expired'?401:409);
          if(observed.meta.status==='limit')throw controlled('incomplete','首屏SSR业务数量超过只读预览上限。');
          if(observed.meta.status==='schema')throw controlled('schema','首屏SSR分组结构需要核对，未视为空列表。');
          if(mode==='sync'&&phase==='search'){
            const reserve=this.previewWait+6500,epoch={active:true,deadline:end-reserve,tasks:new Set()};
            capture.paginationPhase=true;capture.paginationEpoch=epoch;let paging={attempted:false,stop_reason:'budget'},timedOut=false;
            try{
              paging=await paginateReceive({page,entries:capture.entries,ssr:capture.ssr,remaining,
                reserve,wait:sleep,failed:()=>!!capture.receiveFailure,
                inspect:async()=>{if(capture.failure)throw capture.failure;await inspectPreviewPage(page,{fullBody:true});},
                drain:async()=>{while(epoch.tasks.size){const budget=epoch.deadline-Date.now();if(budget<=0)throw timeoutError();await bounded(Promise.allSettled([...epoch.tasks]),budget);}}});
            }catch(error){
              if(capture.failure)throw capture.failure;
              capture.receiveFailure??=error;timedOut=true;paging={attempted:true,stop_reason:'query_failed'};
            }finally{
              // Fence every body/route before moving to the pickup document.
              // A browser request owns its actual fetch timeout at this phase
              // deadline; if it still cannot settle, close the whole old
              // context before opening a replacement, never just abandon it.
              epoch.active=false;capture.paginationPhase=false;capture.paginationEpoch=null;
            }
            if(epoch.tasks.size){
              capture.acceptingRequests=false;detach();const old=context;
              await bounded(this.releaseAccountContext(account,old),Math.min(1500,remaining()));
              if(this.lifecycle.failedClosures.has(old)||this.lifecycle.contexts.has(old)||account.context===old)throw controlled('unavailable','收件分页页面尚未回收，未启动新的待取页面。',503);
              // Closing the context cancels its native outgoing requests. Late
              // promise continuations are fenced and cannot alter this batch.
              for(const task of epoch.tasks){capture.pending.delete(task);capture.routing.delete(task);}
              await openContext();timedOut=true;capture.receiveFailure??=timeoutError();
            }
            if(paging.attempted||timedOut)capture.pagination=safeReceivePagination(capture.entries,timedOut?'query_failed':paging.stop_reason,!!capture.receiveFailure);
          }
          capture.phase=phase+'_done';if(capture.failure)throw capture.failure;
        }
        // Stop new forwarding first. All already-forwarded routes own their
        // API body reads, so settling both sets drains the full accepted batch.
        capture.acceptingRequests=false;capture.phase='sealing';
        while(capture.pending.size||capture.routing.size)await bounded(Promise.allSettled([...capture.pending,...capture.routing]),Math.min(3500,remaining()));
        if(capture.failure)throw capture.failure;
        await inspectPreviewPage(page,{fullBody:mode==='sync'});remaining();
        capture.phase='evidence_check';
        if(!capture.entries.some(e=>e.kind==='phones')||!capture.entries.some(e=>e.kind==='list'||e.kind==='pickup'))throw controlled('incomplete','官方页面没有返回足够的绑定范围及包裹证据；未视为成功空单。',409);
        capture.phase='generation_check';const finalProfile=await this.profiles.load(id);
        if(!finalProfile||finalProfile.account_id!==id||finalProfile.generation!==version||account.generation!==version||account.context!==context||account.page!==page||this.accounts.get(id)!==account||this.activeLogin.has(id)||page.isClosed?.())throw controlled('stale_generation','本轮预览的账号会话已变化。',409);
        if(capture.failure)throw capture.failure;remaining();
        // Nothing below snapshots or writes profile state. Detach and clone only
        // after the accepted read batch and final generation checks have settled.
        capture.closed=true;detach();
        const entries=structuredClone(capture.entries),ssr=structuredClone(capture.ssr);
        capture.phase='finished';outgoingResult={schema_version:1,account_id:id,generation:version,preview:mode==='preview',complete:false,coverage:'unverified',identity:'unverified',entries,blocked_request_count:capture.blocked};
        if(mode==='sync'){
          outgoingResult.capture_kind='pdd_assistant';outgoingResult.producer_complete=false;
          outgoingResult.scoped_coverage=assistantCoverage(entries,ssr,capture.pagination);
          outgoingResult.warnings=[capture.pagination?'assistant_receive_bounded_pagination_partial':'assistant_receive_first_screen_partial','assistant_identity_unverified'];
          // Persist official refresh state only after verified pickup and generation checks.
          outgoingResult.session_refresh={status:'skipped',reason:'no_verified_pickup_or_guarded_store'};
          if(outgoingResult.scoped_coverage.pickup.complete===true&&typeof this.profiles.saveGuarded==='function'&&remaining()>1500){
            const isCurrent=()=>!capture.failure&&this.accounts.get(id)===account&&account.generation===version&&account.context===context&&account.page===page&&!this.activeLogin.has(id)&&!page.isClosed?.()&&previewRequestPolicy(page.url(),'GET','document').allow===true;
            try{
              await this.save(account,account.detailRotation,{isCurrent});
              outgoingResult.session_refresh={status:'saved'};
            }catch(error){
              if(error?.kind==='stale_generation')throw error;
              outgoingResult.session_refresh={status:'failed',reason:'encrypted_save_failed'};
              outgoingResult.warnings.push('session_refresh_save_failed');
            }
          }
        }
        return outgoingResult;
      }catch(error){
        outgoingError=error instanceof WorkerError?error:controlled('upstream_error','官方诊断未完成，原有状态未改变。');throw outgoingError;
      }finally{
        capture.closed=true;detach();
        if(capture.pending.size||capture.routing.size)await bounded(Promise.allSettled([...capture.pending,...capture.routing]),1000).catch(()=>{});
        // Leave the network guard installed until the context is closed. Late
        // keepalive requests cannot escape during teardown. Preview never saves state.
        const snapshot=diagnosticSnapshot(capture);
        if(outgoingError)outgoingError.preview_diagnostic=snapshot;
        if(outgoingResult)outgoingResult.diagnostic=snapshot;
        const ssr=safeSSRDocuments(capture.ssr);
        if(outgoingError){outgoingError.preview_ssr=ssr;outgoingError.preview_partial={schema_version:1,preview:true,complete:false,coverage:'unverified',identity:'unverified',entries:capture.entries,diagnostic:snapshot,ssr};}
        if(outgoingResult)outgoingResult.ssr=ssr;
        try{if(context){if(account.context===context)await this.releaseAccountContext(account,context);else await context.close();}if(mode==='sync'&&this.lifecycle.failedClosures.has(context))throw controlled('unavailable','助手页面仍待资源回收。',503);}
        catch{const closeError=controlled('unavailable','隔离诊断页面释放未完成。',503);closeError.preview_diagnostic=snapshot;closeError.preview_ssr=ssr;throw closeError;}
      }
  }
}
