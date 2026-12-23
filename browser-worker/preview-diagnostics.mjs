import { createHash } from 'node:crypto';
export const PHASES=Object.freeze(['not_started','profile_loaded','context_ready','guard_installed','search_navigation','search_observing','search_done','pickup_navigation','pickup_observing','pickup_done','evidence_check','generation_check','finished']);
export const METHODS=Object.freeze(['GET','POST','OPTIONS','OTHER']);
export const RESOURCES=Object.freeze(['document','script','stylesheet','image','font','xhr','fetch','other']);
export const SCOPES=Object.freeze(['official','asset','other']);
export const ERROR_NAMES=Object.freeze(['TypeError','ReferenceError','SyntaxError','SecurityError','OTHER']);
export const REASONS=Object.freeze(['blocked','blocked_navigation','verification_required','auth_expired','terms_required','cross_page','post_schema','websocket','forward_failed']);
export const SEGMENTS=Object.freeze(['api','proxy','apoc','express','detail','express_trackbox','list','tab','cabinet','package','pickup','manual','outcabinet','remove','bind','mobile','station','in','lobit','binding','new','alias','unbind','by','uid','user','close','francis','code','auth','query','verify','server','_stm','userinfo','user_info','profile','account','session','login','refresh','caterham','v3','push_express','dunkirk','notification','window','operation','arsenal','consult_goods_price','common','grey','pmm','front_err','front_log','defined','cmt','trace','ssr','assets','js','css','psnl_goods_help.html','login.html','login_verification.html','personal.html','static']);
const API_HOSTS=new Set(['mobile.yangkeduo.com','api.pinduoduo.com']);
const ASSETS=new Set(['static.pddpic.com','promotion.pddpic.com','funimg.pddpic.com','commimg.pddpic.com','images.pinduoduo.com','pfile.pddpic.com']);
const shapeTypes=new Set(['absent','null','array','object','other']);
const max=(n,limit=10000)=>Number.isSafeInteger(n)&&n>=0?Math.min(n,limit):0;
const zeroKinds=()=>({phones:0,tabs:0,list:0,pickup:0});
export function describeRequest(url,method,resource,reason){
  let scope='other',template='/<external>',hash='';
  try{
    const u=new URL(url);scope=API_HOSTS.has(u.hostname)?'official':ASSETS.has(u.hostname)?'asset':'other';
    if(scope!=='other'){
      const path=u.pathname.replace(/^\/proxy\/api\/api\//,'/api/');
      const parts=path.split('/').filter(Boolean).slice(0,12);
      // Never return hostnames, query strings, request data, unknown segment
      // literals or long/numeric/encoded IDs. Hash input also masks those IDs.
      const dynamic=s=>s.length>48||/[0-9]{5,}|%|[^a-zA-Z0-9_.-]/.test(s)||/^[a-f0-9]{8,}$/i.test(s);
      template='/'+parts.map(s=>dynamic(s)?'<id>':SEGMENTS.includes(s)?s:'<segment>').join('/');
      hash=createHash('sha256').update('preview-path/v2:'+parts.map(s=>dynamic(s)?'<id>':s).join('/')).digest('hex').slice(0,24);
    }
  }catch{}
  return {scope,path_template:template.slice(0,180),path_hash:hash,method:METHODS.includes(method)?method:'OTHER',resource:RESOURCES.includes(resource)?resource:'other',reason:REASONS.includes(reason)?reason:'blocked',count:1};
}
export function recordBlocked(capture,url,method,resource,reason){
  const item=describeRequest(url,method,resource,reason),key=JSON.stringify({...item,count:0});
  const previous=capture.blockedPaths.find(x=>x.key===key);
  if(previous)previous.count=Math.min(10000,previous.count+1);
  else if(capture.blockedPaths.length<24)capture.blockedPaths.push({...item,key});
  else capture.blockedOverflow++;
}
export function normalizeShape(value){
  const obj=value&&typeof value==='object'?value:{};
  const allowedRaw=['store'],allowedStore=['phoneList','expressTabs','mailExpressTabs','expressListData','noPickupPackageData','isNativePlatform','showNoPickupPackage'];
  const names=(values,allowed)=>Array.isArray(values)?[...new Set(values.filter(x=>allowed.includes(x)))].sort():[];
  return {raw_kind:shapeTypes.has(obj.raw_kind)?obj.raw_kind:'absent',raw_top_keys:names(obj.raw_top_keys,allowedRaw),raw_other_key_count:max(obj.raw_other_key_count,100),
    store_kind:shapeTypes.has(obj.store_kind)?obj.store_kind:'absent',store_known_keys:names(obj.store_known_keys,allowedStore),
    phone_rows:max(obj.phone_rows),receive_tab_rows:max(obj.receive_tab_rows),send_tab_rows:max(obj.send_tab_rows),list_group_count:max(obj.list_group_count,32),list_rows:max(obj.list_rows),pickup_rows:max(obj.pickup_rows),pickup_count:max(obj.pickup_count),
    main_present:obj.main_present===true,main_child_count:max(obj.main_child_count,1000),script_count:max(obj.script_count,1000),document_ready:obj.document_ready===true,
    native_flag:obj.native_flag===true,no_pickup_view:obj.no_pickup_view===true};
}
export async function inspectInitialShape(page){
  // PREVIEW_SSR_SHAPE_ONLY: known official window.rawData.store field names
  // come from downloaded official assistant_search / assistant_pickup bundles.
  return normalizeShape(await page.evaluate(()=>{
    const kind=x=>x===undefined?'absent':x===null?'null':Array.isArray(x)?'array':typeof x==='object'?'object':'other';
    const raw=window.rawData,store=raw&&typeof raw==='object'&&!Array.isArray(raw)?raw.store:undefined;
    const rawKeys=['store'],storeKeys=['phoneList','expressTabs','mailExpressTabs','expressListData','noPickupPackageData','isNativePlatform','showNoPickupPackage'];
    const own=(x,k)=>!!x&&typeof x==='object'&&Object.hasOwn(x,k),len=x=>Array.isArray(x)?Math.min(x.length,10000):0;
    const lists=store?.expressListData,groups=lists&&typeof lists==='object'&&!Array.isArray(lists)?Object.values(lists).slice(0,32):[];
    const main=document.querySelector('#main');
    return {raw_kind:kind(raw),raw_top_keys:rawKeys.filter(k=>own(raw,k)),raw_other_key_count:raw&&typeof raw==='object'?Math.min(100,Object.keys(raw).filter(k=>!rawKeys.includes(k)).length):0,
      store_kind:kind(store),store_known_keys:storeKeys.filter(k=>own(store,k)),phone_rows:len(store?.phoneList),receive_tab_rows:len(store?.expressTabs),send_tab_rows:len(store?.mailExpressTabs),
      list_group_count:groups.length,list_rows:groups.reduce((n,x)=>n+len(x?.list),0),pickup_rows:len(store?.noPickupPackageData?.combine_list),pickup_count:Number.isSafeInteger(store?.noPickupPackageData?.count)?store.noPickupPackageData.count:0,
      main_present:!!main,main_child_count:main?.children?.length||0,script_count:document.scripts?.length||0,document_ready:['interactive','complete'].includes(document.readyState),native_flag:store?.isNativePlatform===true,no_pickup_view:store?.showNoPickupPackage===true};
  }));
}
export function diagnosticSnapshot(capture){
  const entries=capture.entries||[],accepted=zeroKinds();let phones=0,receive=0,send=0,pickup=0;
  for(const e of entries){if(e.kind in accepted)accepted[e.kind]++;if(e.kind==='phones')phones=Math.max(phones,e.data?.new_binding_list?.length||0);if(e.kind==='list'){receive+=e.data?.track_info_list?.length||0;send+=e.data?.mail_order_list?.length||0;}if(e.kind==='pickup')pickup+=e.data?.combine_list?.length||0;}
  return safeDiagnostic({schema_version:2,phase:PHASES.includes(capture.phase)?capture.phase:'not_started',captured_responses:max(entries.length),entry_types:Object.keys(accepted).filter(k=>accepted[k]>0).sort(),accepted_responses:accepted,
    api_responses_seen:Object.fromEntries(Object.keys(accepted).map(k=>[k,max(capture.apiSeen?.[k])])),binding_rows_max:max(phones),receive_rows_observed:max(receive),send_rows_observed:max(send),pickup_rows_observed:max(pickup),
    blocked_requests:max(capture.blocked),blocked_overflow:max(capture.blockedOverflow),allowed_requests:max(capture.allowed),page_error_count:max(capture.pageErrors),console_error_count:max(capture.consoleErrors),request_failed_count:max(capture.requestFailed),
    error_names:Object.fromEntries(ERROR_NAMES.map(k=>[k,max(capture.errorNames?.[k])])),blocked_paths:(capture.blockedPaths||[]).map(({key,...x})=>({...x,count:max(x.count)})),initial_shapes:(capture.initialShapes||[]).slice(0,2).map(x=>({page:x.page==='pickup'?'pickup':'search',...normalizeShape(x)}))});
}
export function safeDiagnostic(value){
  const x=value&&typeof value==='object'?value:{},kinds=['phones','tabs','list','pickup'];
  const out={schema_version:2,phase:PHASES.includes(x.phase)?x.phase:'not_started',entry_types:Array.isArray(x.entry_types)?[...new Set(x.entry_types.filter(k=>kinds.includes(k)))].sort():[],accepted_responses:Object.fromEntries(kinds.map(k=>[k,max(x.accepted_responses?.[k])])),api_responses_seen:Object.fromEntries(kinds.map(k=>[k,max(x.api_responses_seen?.[k])]))};
  out.error_names=Object.fromEntries(ERROR_NAMES.map(k=>[k,max(x.error_names?.[k])]));
  for(const key of ['captured_responses','binding_rows_max','receive_rows_observed','send_rows_observed','pickup_rows_observed','blocked_requests','blocked_overflow','allowed_requests','page_error_count','console_error_count','request_failed_count'])out[key]=max(x[key]);
  out.blocked_paths=(Array.isArray(x.blocked_paths)?x.blocked_paths:[]).slice(0,24).map(item=>{
    const raw=item&&typeof item==='object'?item:{},parts=typeof raw.path_template==='string'?raw.path_template.split('/').slice(1):[];
    const valid=parts.length>0&&parts.length<=12&&parts.every(s=>SEGMENTS.includes(s)||['<id>','<segment>','<external>'].includes(s));
    return {scope:SCOPES.includes(raw.scope)?raw.scope:'other',path_template:valid?'/'+parts.join('/'):'/<external>',path_hash:typeof raw.path_hash==='string'&&/^[a-f0-9]{24}$/.test(raw.path_hash)?raw.path_hash:'',method:METHODS.includes(raw.method)?raw.method:'OTHER',resource:RESOURCES.includes(raw.resource)?raw.resource:'other',reason:REASONS.includes(raw.reason)?raw.reason:'blocked',count:max(raw.count)};
  });
  out.initial_shapes=(Array.isArray(x.initial_shapes)?x.initial_shapes:[]).slice(0,2).map(s=>({page:s?.page==='pickup'?'pickup':'search',...normalizeShape(s)}));return out;
}
