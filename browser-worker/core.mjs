import { randomBytes, createCipheriv, createDecipheriv, timingSafeEqual } from 'node:crypto';
import { mkdir, lstat, readFile, writeFile, rename, chmod, unlink } from 'node:fs/promises';
import path from 'node:path';
import { renameSync } from 'node:fs';

export class WorkerError extends Error {
  constructor(kind, message, status=502) { super(message); this.kind=kind; this.status=status; }
}
export function accountId(value) {
  if(typeof value!=='string'||!/^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$/.test(value))throw new WorkerError('invalid_input','账号标识无效。',400);
  return value;
}
export function generation(value) {
  if(!Number.isSafeInteger(value)||value<0)throw new WorkerError('invalid_input','会话版本无效。',400);
  return value;
}
export async function privateDirectory(directory) {
  await mkdir(directory,{recursive:true,mode:0o700});
  const stat=await lstat(directory);
  if(!stat.isDirectory()||stat.isSymbolicLink())throw new WorkerError('config','私有存储目录无效。',500);
  await chmod(directory,0o700);
}
async function secretFile(directory,filename,size) {
  await privateDirectory(directory);const filenamePath=path.join(directory,filename);
  try { await writeFile(filenamePath,randomBytes(size),{flag:'wx',mode:0o600}); }
  catch(error) { if(error.code!=='EEXIST')throw error; }
  const stat=await lstat(filenamePath);
  if(!stat.isFile()||stat.isSymbolicLink())throw new WorkerError('config','密钥文件无效。',500);
  await chmod(filenamePath,0o600);const key=await readFile(filenamePath);
  if(key.length!==size)throw new WorkerError('config','密钥文件格式无效。',500);
  return key;
}
export async function rpcSecret(directory) { return (await secretFile(directory,'rpc.key',32)).toString('hex'); }
export function authenticated(header,secret) {
  if(typeof header!=='string'||!/^[0-9a-f]{64}$/.test(header)||typeof secret!=='string'||secret.length!==64)return false;
  return timingSafeEqual(Buffer.from(header,'hex'),Buffer.from(secret,'hex'));
}
export class EncryptedProfiles {
  constructor(directory,key) { this.directory=directory;this.key=key; }
  static async open(directory) { return new EncryptedProfiles(directory,await secretFile(directory,'state.key',32)); }
  file(id) { return path.join(this.directory,accountId(id)+'.state.enc'); }
  async load(id) {
    const filename=this.file(id);let body;
    try { const stat=await lstat(filename);if(!stat.isFile()||stat.isSymbolicLink()||stat.size>32_000_000)throw new Error();body=await readFile(filename,'utf8'); }
    catch(error) { if(error.code==='ENOENT')return null;throw new WorkerError('state_error','账号的加密会话无法读取，原文件已保留。',500); }
    try {
      const envelope=JSON.parse(body);if(envelope.version!==1)throw new Error();
      const iv=Buffer.from(envelope.iv,'base64'),tag=Buffer.from(envelope.tag,'base64');
      if(iv.length!==12||tag.length!==16)throw new Error();
      const decipher=createDecipheriv('aes-256-gcm',this.key,iv);decipher.setAAD(Buffer.from('family-parcel-browser/v1/'+id));decipher.setAuthTag(tag);
      const plain=Buffer.concat([decipher.update(Buffer.from(envelope.ciphertext,'base64')),decipher.final()]);
      const saved=JSON.parse(plain.toString('utf8'));
      if(saved.account_id!==id||!saved.storage_state||!Array.isArray(saved.storage_state.cookies)||!Array.isArray(saved.storage_state.origins))throw new Error();
      generation(saved.generation);return saved;
    } catch { throw new WorkerError('state_error','账号的加密会话校验失败，原文件已保留。',500); }
  }
  async saveGuarded(id,saved,isCurrent) {
    if(typeof isCurrent!=='function')throw new WorkerError('state_error','会话保存缺少版本校验。',500);
    return this.save(id,saved,{isCurrent});
  }
  async save(id,saved,{isCurrent=null}={}) {
    accountId(id);generation(saved.generation);
    if(saved.account_id!==id||!saved.storage_state||!Array.isArray(saved.storage_state.cookies)||!Array.isArray(saved.storage_state.origins))throw new WorkerError('state_error','浏览器会话格式无效。',500);
    const iv=randomBytes(12),cipher=createCipheriv('aes-256-gcm',this.key,iv);cipher.setAAD(Buffer.from('family-parcel-browser/v1/'+id));
    const ciphertext=Buffer.concat([cipher.update(JSON.stringify(saved),'utf8'),cipher.final()]);
    const encoded=JSON.stringify({version:1,iv:iv.toString('base64'),tag:cipher.getAuthTag().toString('base64'),ciphertext:ciphertext.toString('base64')});
    const filename=this.file(id),temporary=filename+'.'+randomBytes(8).toString('hex')+'.tmp';
    try {
      if(isCurrent&&isCurrent()!==true)throw new WorkerError('stale_generation','旧查询未覆盖新授权。',409);
      await writeFile(temporary,encoded,{flag:'wx',mode:0o600});
      if(isCurrent){
        if(isCurrent()!==true)throw new WorkerError('stale_generation','旧查询未覆盖新授权。',409);
        // No await between the final generation check and atomic commit.
        renameSync(temporary,filename);
      }else await rename(temporary,filename);
    }
    finally { await unlink(temporary).catch(()=>{}); }
  }
}

const API_HOSTS=new Set(['mobile.yangkeduo.com','api.pinduoduo.com']);
export const OFFICIAL_ORIGIN='https://mobile.yangkeduo.com';
export function officialPage(value) {
  try {
    const url=new URL(value);
    if(url.protocol!=='https:'||url.hostname!=='mobile.yangkeduo.com'||url.username||url.password||url.port)return null;
    if(!['/login.html','/personal.html','/orders.html','/order.html','/goods_express.html'].includes(url.pathname))return null;
    return url.href;
  } catch { return null; }
}
export function classifyEndpoint(value) {
  let url;try { url=new URL(value); }catch { return null; }
  if(url.protocol!=='https:'||!API_HOSTS.has(url.hostname)||url.username||url.password||url.port)return null;
  let pathname=url.pathname.replace(/^\/proxy\/api\//,'/').replace(/^\/api\//,'/');
  if(/^\/?aristotle\/order_list_v[34]\/?$/.test(pathname))return {kind:'list',endpoint:pathname.match(/order_list_v[34]/)[0]};
  const order=pathname.match(/^\/?order\/([A-Za-z0-9_-]{1,100})(\/shipping)?\/?$/);
  if(order)return {kind:order[2]?'shipping':'detail',order_sn:order[1]};
  if(pathname==='/express/shipping/track')return {kind:'shipping',order_sn:url.searchParams.get('order_sn')||''};
  if(pathname==='/express/split/pack')return {kind:'split',order_sn:url.searchParams.get('order_sn')||''};
  return null;
}
export function responseFailure(status,body) {
  const candidates=[body,body?.result,body?.data].filter(v=>v&&typeof v==='object');
  const codes=candidates.flatMap(v=>[v.error_code,v.errorCode,v.code]).filter(v=>v!==undefined&&v!==null).map(String);
  if(status===401||codes.includes('40001'))return new WorkerError('auth_expired','拼多多登录已失效，请只为此账号重新授权。',401);
  if(status===429)return new WorkerError('rate_limited','拼多多暂时限制查询频率，请稍后再试。',429);
  if(status===424||codes.some(c=>['40017','45054','54001','54002','54003','54016','54017'].includes(c)))return new WorkerError('verification_required','拼多多要求账号本人完成官方页面验证，旧会话和查询记录已保留。',409);
  if(status<200||status>=300||codes.some(c=>!['0','200'].includes(c))||candidates.some(value=>
    ['success','ok'].some(key=>Object.hasOwn(value,key)&&value[key]!==true)||
    ['error','error_msg','errorMsg'].some(key=>Object.hasOwn(value,key)&&Boolean(value[key]))
  ))return new WorkerError('upstream_error','拼多多查询响应异常，已有记录已保留。');
  return null;
}
export function listPayload(body) {
  for(const candidate of [body,body?.result,body?.data])if(candidate&&typeof candidate==='object'&&Array.isArray(candidate.orders))return candidate;
  return null;
}
export function safePayload(value,depth=0) {
  if(depth>35)throw new WorkerError('schema','拼多多响应层级异常。');
  if(Array.isArray(value))return value.map(item=>safePayload(item,depth+1));
  if(value&&typeof value==='object')return Object.fromEntries(Object.entries(value).filter(([key])=>!/(?:cookie|authorization|access.?token|refresh.?token|anti.?content|password|session.?token|verify.?auth.?token)/i.test(key)).map(([key,item])=>[key,safePayload(item,depth+1)]));
  return value;
}
function orderIdentity(order) {
  if(!order||typeof order!=='object'||Array.isArray(order))return null;
  const snake=order.order_sn,camel=order.orderSn;
  if(snake!==undefined&&camel!==undefined&&String(snake)!==String(camel))return null;
  const id=String(snake??camel??'');return /^[A-Za-z0-9_-]{1,100}$/.test(id)?id:null;
}
function normalizeOrder(order) {
  const id=orderIdentity(order);if(!id)return null;
  const clean=safePayload(order);if(!Object.hasOwn(clean,'order_sn'))clean.order_sn=id;
  // Preserve the document's original fields; aliases bridge the verified
  // server-rendered camelCase list with the network snake_case list.
  for(const [camel,snake]of Object.entries({orderGoods:'order_goods',shippingStatus:'shipping_status',combinedOrderStatus:'combined_order_status',orderStatusPrompt:'order_status_prompt',statusPrompt:'status_prompt',expressInfo:'express_info',multiExpressInfos:'multi_express_infos',trackingNumber:'tracking_number'}))
    if(Object.hasOwn(clean,camel)&&!Object.hasOwn(clean,snake))clean[snake]=clean[camel];
  return clean;
}
function bootstrapValid(value) {
  if(!value||value.source!=='window.rawData.ordersStore.orders'||value.document_path!=='/orders.html'||value.endpoint!=='order_list_v4'||value.type!=='all'||value.use_v4_api!==true||!Array.isArray(value.orders)||value.orders.length===0||value.orders.length>300||value.count!==value.orders.length||value.next_offset_source!=='orders[-1].offset')return false;
  const ids=value.orders.map(orderIdentity),last=value.orders.at(-1),cursor=value.next_offset;
  return ids.every(Boolean)&&new Set(ids).size===ids.length&&(typeof cursor==='string'||Number.isSafeInteger(cursor))&&String(cursor)!==''&&String(cursor)!=='0'&&Object.hasOwn(last,'offset')&&String(last.offset)===String(cursor);
}
export function listMeta(postData,body,endpoint) {
  const request=postData&&typeof postData==='object'?postData:{};
  const cursor=value=>(typeof value==='string'||Number.isSafeInteger(value))?value:null;
  const last=body.orders.at(-1);let next=null,source='missing';
  if(endpoint==='order_list_v4'){
    if(last&&Object.hasOwn(last,'offset')){next=cursor(last.offset);source='orders[-1].offset';}
  }else if(endpoint==='order_list_v3'){
    if(body.offset){next=cursor(body.offset);source='response.offset';}
    else if(last){next=cursor(last.order_sn??last.orderSn);source='orders[-1].order_sn';}
  }
  return {type:typeof request.type==='string'?request.type:'',page:Number.isSafeInteger(request.page)?request.page:null,
    size:Number.isSafeInteger(request.size)?request.size:null,offset:Object.hasOwn(request,'offset')?cursor(request.offset):null,
    response_offset:next,response_offset_source:source,count:body.orders.length,
    ...Object.hasOwn(body,'has_more')?{has_more:body.has_more}:{},...Object.hasOwn(body,'hasMore')?{hasMore:body.hasMore}:{}};
}
export class CaptureBundle {
  constructor(id,version) { this.account_id=accountId(id);this.generation=generation(version);this.entries=[];this.bootstrap=null;this.failures=[];this.pending=new Set();this.requests=new Set();this.listSequence=0;this.observation=0;this.lastValidList=0;this.maxEntries=2500; }
  recordFailure(error) { error.observed=++this.observation;this.failures.push(error); }
  acceptBootstrap(store,documentUrl) {
    let url;try{url=new URL(documentUrl);}catch{return null;}
    if(url.origin!==OFFICIAL_ORIGIN||url.pathname!=='/orders.html'||url.searchParams.get('type')!=='0'||!store)return null;
    if(!['all','0',0].includes(store.type)||store.useV4Api!==true||!Array.isArray(store.orders))return null;
    if(!store.orders.length)return null; // A document-only empty list is not termination/authentication proof.
    const orders=store.orders.map(normalizeOrder);
    const bootstrap={source:'window.rawData.ordersStore.orders',document_path:'/orders.html',endpoint:'order_list_v4',type:'all',use_v4_api:true,count:orders.length,orders,next_offset:store.orders.at(-1)?.offset,next_offset_source:'orders[-1].offset'};
    if(!bootstrapValid(bootstrap)){this.recordFailure(new WorkerError('schema','拼多多首屏订单或游标结构待核对，未当作完整分页。'));return null;}
    if(this.bootstrap){this.recordFailure(new WorkerError('schema','拼多多首屏订单被重复替换，未确认完整分页。'));return null;}
    this.bootstrap=bootstrap;return bootstrap;
  }
  acceptDocument(kind,orderSn,value,documentUrl) {
    let url;try{url=new URL(documentUrl);}catch{return null;}
    const wanted=kind==='detail'?'/order.html':kind==='shipping'?'/goods_express.html':null;
    if(!wanted||url.origin!==OFFICIAL_ORIGIN||url.pathname!==wanted||url.searchParams.get('order_sn')!==orderSn||!orderIdentity({order_sn:orderSn}))return null;
    let raw;
    if(kind==='detail'){
      if(orderIdentity(value)!==orderSn)return null;
      const keys=['orderGoods','order_goods','expressInfo','express_info','shippingStatus','shipping_status','combinedOrderStatus','combined_order_status'];
      if(!keys.some(key=>Object.hasOwn(value,key)))return null;
      raw={data:value};
    }else{
      const shipping=value?.traceData?.shipping;
      if(orderIdentity(shipping)!==orderSn||typeof shipping.trackingNumber!=='string'||!shipping.trackingNumber.trim()||!Array.isArray(shipping.traces))return null;
      const failure=responseFailure(200,value?.traceData);if(failure){this.recordFailure(failure);return null;}
      raw={store:{traceData:value.traceData,...value.cabinetData&&typeof value.cabinetData==='object'&&!Array.isArray(value.cabinetData)?{cabinetData:value.cabinetData}:{}}};
    }
    if(this.entries.length>=this.maxEntries){this.recordFailure(new WorkerError('incomplete','本轮采集达到安全上限，已保留之前记录。'));return null;}
    const entry={kind,order_sn:orderSn,source:'document',document_path:wanted,data:safePayload(raw)};this.entries.push(entry);return entry;
  }
  accept(endpoint,status,body,postData={}) {
    const failure=responseFailure(status,body);if(failure){this.recordFailure(failure);return null;}
    if(this.entries.length>=this.maxEntries){this.recordFailure(new WorkerError('incomplete','本轮采集达到安全上限，已保留之前记录。'));return null;}
    if(endpoint.kind==='list') {
      const payload=listPayload(body);
      if(!payload){this.recordFailure(new WorkerError('schema','拼多多订单列表缺少明确 orders 数组，未按空列表处理。'));return null;}
      if(payload.orders.some(order=>!orderIdentity(order))){
        this.recordFailure(new WorkerError('schema','拼多多订单标识结构异常，未确认登录或空列表。'));return null;
      }
      const moreKeys=['has_more','hasMore'].filter(key=>Object.hasOwn(payload,key));
      if(moreKeys.some(key=>typeof payload[key]!=='boolean'||(!payload.orders.length&&payload[key]!==false))||moreKeys.length===2&&payload.has_more!==payload.hasMore){
        this.recordFailure(new WorkerError('schema','拼多多分页结束标记矛盾或未知，未按空列表处理。'));return null;
      }
      const entry={kind:'list',data:safePayload(body),meta:{endpoint:endpoint.endpoint||'order_list',...listMeta(postData,payload,endpoint.endpoint)},sequence:++this.listSequence};
      this.entries.push(entry);if(entry.meta.type===''||entry.meta.type==='all')this.lastValidList=++this.observation;return entry;
    }
    if(!body||typeof body!=='object'||Array.isArray(body)){this.recordFailure(new WorkerError('schema','拼多多详情结构异常。'));return null;}
    const objects=[body,body.result,body.data].filter(item=>item&&typeof item==='object'&&!Array.isArray(item));
    const detailKeys=['order_goods','orderGoods','shipping_status','shippingStatus','combined_order_status','combinedOrderStatus','order_status_prompt','orderStatusPrompt','status_prompt','statusPrompt','order_prompt','express_info','expressInfo','multi_express_infos','multiExpressInfos','tracking_number','trackingNumber'];
    const shippingKeys=['traces','trace_list','traceList','tracking_number','trackingNumber','pdd_status','pddStatus'];
    const valid=endpoint.kind==='detail'?objects.some(item=>detailKeys.some(key=>Object.hasOwn(item,key))):endpoint.kind==='split'?objects.some(item=>Array.isArray(item.list)):objects.some(item=>{
      const shipping=Object.hasOwn(item,'shipping')?item.shipping:item;
      return shipping&&typeof shipping==='object'&&!Array.isArray(shipping)&&shippingKeys.some(key=>Object.hasOwn(shipping,key));
    });
    if(!valid){this.recordFailure(new WorkerError('schema','拼多多详情缺少可确认的订单或物流结构，未当作空结果。'));return null;}
    const entry={...endpoint,data:safePayload(body)};this.entries.push(entry);return entry;
  }
  validList() { return this.entries.some(entry=>entry.kind==='list'&&(entry.meta.type===''||entry.meta.type==='all')); }
  failure() { return this.failures.find(e=>['auth_expired','verification_required','rate_limited'].includes(e.kind))||this.failures[0]||null; }
  result(complete,warnings=[]) {
    const orders=new Map(),pages=[],details=[],shipments=[];
    if(this.bootstrap)for(const order of this.bootstrap.orders)orders.set(orderIdentity(order),order);
    for(const entry of this.entries){
      if(entry.kind==='list'){
        if(entry.meta.type&&entry.meta.type!=='all')continue;
        const payload=listPayload(entry.data);
        for(const order of payload.orders){const id=String(order?.order_sn??order?.orderSn??'');if(id)orders.set(id,order);}
        pages.push({endpoint:entry.meta.endpoint,page:entry.meta.page,request_page:entry.meta.page,observation_page:pages.length+1,offset:entry.meta.offset,next_offset:entry.meta.response_offset,next_offset_source:entry.meta.response_offset_source,count:payload.orders.length,terminal:payload.orders.length===0,success:true,
          ...Object.hasOwn(entry.meta,'has_more')?{has_more:entry.meta.has_more}:{},...Object.hasOwn(entry.meta,'hasMore')?{hasMore:entry.meta.hasMore}:{}});
      }else if(entry.kind==='detail')details.push({order_sn:entry.order_sn,...entry.source?{source:entry.source,document_path:entry.document_path}:{},raw:entry.data});
      else shipments.push({order_sn:entry.order_sn,kind:entry.kind,...entry.source?{source:entry.source,document_path:entry.document_path}:{},raw:entry.data});
    }
    const evidence=new PaginationEvidence();if(this.bootstrap)evidence.addBootstrap(this.bootstrap);for(const entry of this.entries)evidence.add(entry);
    complete=Boolean(complete&&evidence.complete&&!evidence.stalled);
    return {schema_version:1,provider:'pdd',account_id:this.account_id,generation:this.generation,captured_at:new Date().toISOString(),authenticated:this.validList(),status:complete?'ready':'partial',complete,
      orders:[...orders.values()],details,shipments,pages,...this.bootstrap?{bootstrap:this.bootstrap}:{},warnings:[...new Set(warnings)]};
  }
}
export class PaginationEvidence {
  constructor() { this.seenOrders=new Set();this.seenRequests=new Set();this.pages=[];this.bootstrap=null;this.complete=false;this.stalled=false; }
  addBootstrap(value) {
    if(this.bootstrap||this.pages.length||!bootstrapValid(value)){this.stalled=true;return;}
    this.bootstrap=value;for(const order of value.orders)this.seenOrders.add(orderIdentity(order));
  }
  add(entry) {
    if(entry.kind!=='list'||(entry.meta.type&&entry.meta.type!=='all'))return;
    if(this.stalled)return;
    if(this.complete){this.stalled=true;this.complete=false;return;}
    const payload=listPayload(entry.data),ids=payload.orders.map(order=>String(order?.order_sn??order?.orderSn??'')).filter(Boolean);
    if(ids.length!==payload.orders.length){this.stalled=true;return;}
    const current=entry.meta,previous=this.pages.at(-1);
    const initial=current.page===1&&(current.offset===''||current.offset===0||current.offset==='0');
    const hasCursor=value=>value!==null&&value!==undefined&&value!=='';
    const sameCursor=(a,b)=>hasCursor(a)&&hasCursor(b)&&String(a)===String(b);
    if(!previous){
      const linked=this.bootstrap&&current.endpoint==='order_list_v4'&&current.page===1&&sameCursor(this.bootstrap.next_offset,current.offset);
      if(current.type!=='all'||(this.bootstrap?!linked:!initial)){this.stalled=true;return;}
    }else{
      const pageAdvance=Number.isSafeInteger(current.page)&&Number.isSafeInteger(previous.page)&&current.page===previous.page+1;
      const cursorAdvance=sameCursor(previous.response_offset,current.offset)&&!sameCursor(previous.offset,current.offset);
      const contradicted=hasCursor(previous.response_offset)&&!sameCursor(previous.response_offset,current.offset);
      if(contradicted||(!pageAdvance&&!cursorAdvance)||sameCursor(previous.offset,current.offset)){this.stalled=true;return;}
    }
    const requestId=JSON.stringify([entry.meta.type,entry.meta.page,entry.meta.offset]);
    const progress=ids.some(id=>!this.seenOrders.has(id));
    if((this.pages.length||this.bootstrap)&&(this.seenRequests.has(requestId)||(payload.orders.length&&!progress))){this.stalled=true;return;}
    this.seenRequests.add(requestId);ids.forEach(id=>this.seenOrders.add(id));this.pages.push(entry.meta);
    // Do not infer the end from page length, maxRounds, a timeout or scroll.
    // Empty successful orders is explicit. Other end markers need real schema
    // verification before they can promote an incomplete capture to complete.
    if(payload.orders.length===0)this.complete=true;
  }
}
export function validateInput(input,width=390,height=844) {
  if(!input||typeof input!=='object'||Array.isArray(input))throw new WorkerError('invalid_input','登录操作格式无效。',400);
  const coordinate=(value,max)=>Number.isFinite(value)&&value>=0&&value<max;
  const point=value=>value&&coordinate(value.x,width)&&coordinate(value.y,height);
  const allowed={click:['kind','x','y'],drag:['kind','from','to'],type:['kind','text'],key:['kind','key']};
  if(!allowed[input.kind]||Object.keys(input).some(key=>!allowed[input.kind].includes(key)))throw new WorkerError('invalid_input','仅支持页面点击、拖动、输入与按键。',400);
  if(input.kind==='click'&&(!coordinate(input.x,width)||!coordinate(input.y,height)))throw new WorkerError('invalid_input','点击位置超出登录画面。',400);
  if(input.kind==='drag'&&(!point(input.from)||!point(input.to)))throw new WorkerError('invalid_input','拖动位置超出登录画面。',400);
  if(input.kind==='type'&&(typeof input.text!=='string'||input.text.length<1||input.text.length>256||/[\x00]/.test(input.text)))throw new WorkerError('invalid_input','输入文字长度无效。',400);
  if(input.kind==='key'&&!['Backspace','Delete','Tab','Enter','Escape','ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End','Control+A','Meta+A'].includes(input.key))throw new WorkerError('invalid_input','此按键不受支持。',400);
  return input;
}
