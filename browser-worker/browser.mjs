import { randomBytes } from 'node:crypto';
import { WorkerError, accountId, generation, CaptureBundle, PaginationEvidence, classifyEndpoint, officialPage, OFFICIAL_ORIGIN, validateInput } from './core.mjs';
import { BrowserLifecycle } from './browser-lifecycle.mjs';

const VIEWPORT=Object.freeze({width:390,height:844});
const PNG_SIGNATURE=Buffer.from([137,80,78,71,13,10,26,10]);
function qrPng(snapshot){
  if(!snapshot?.official||snapshot.loading||snapshot.failed||!snapshot.complete)return null;
  const src=snapshot.src;
  if(typeof src!=='string'||src.length>1000000||!src.startsWith('data:image/png;base64,'))return null;
  const encoded=src.slice('data:image/png;base64,'.length);
  if(!/^[A-Za-z0-9+/]+={0,2}$/.test(encoded)||encoded.length%4)return null;
  const png=Buffer.from(encoded,'base64');
  if(png.toString('base64')!==encoded||png.length<45||!png.subarray(0,8).equals(PNG_SIGNATURE)||png.readUInt32BE(8)!==13||png.toString('ascii',12,16)!=='IHDR')return null;
  const width=png.readUInt32BE(16),height=png.readUInt32BE(20);
  if(width<64||width>2048||width!==height||snapshot.width!==width||snapshot.height!==height)return null;
  if(png.readUInt32BE(png.length-12)!==0||png.toString('ascii',png.length-8,png.length-4)!=='IEND')return null;
  return png;
}
const wait=milliseconds=>new Promise(resolve=>setTimeout(resolve,milliseconds));
const deadlineError=()=>new WorkerError('incomplete','本轮浏览器查询达到时间上限，已有记录继续保留。');
async function until(predicate,milliseconds){
  const end=Date.now()+milliseconds;
  while(Date.now()<end){const result=predicate();if(result)return result;await wait(100);}
  return null;
}
function bounded(promise,milliseconds){
  let timer;return Promise.race([promise,new Promise((_,reject)=>{timer=setTimeout(()=>reject(deadlineError()),milliseconds);})]).finally(()=>clearTimeout(timer));
}
export function serial(holder,task){
  const next=(holder.queue||Promise.resolve()).catch(()=>{}).then(task);holder.queue=next.then(()=>undefined,()=>undefined);return next;
}
function loginIdentityText(value,limit=160){
  return typeof value==='string'&&value.length<=limit&&!/[\u0000-\u001f\u007f]/.test(value)?value.trim():'';
}
async function pddLoginIdentity(context){
  // This cookie is read only after a fresh authenticated order-list response.
  // api_uid is deliberately excluded: it can identify an anonymous visitor.
  const cookies=await context.cookies([OFFICIAL_ORIGIN]);
  const values=new Set(cookies.filter(cookie=>cookie.name==='pdd_user_id'
    &&['yangkeduo.com','mobile.yangkeduo.com'].includes(cookie.domain?.replace(/^\./,''))
    &&cookie.path==='/'&&(cookie.expires===undefined||cookie.expires===-1||cookie.expires>Date.now()/1000))
    .map(cookie=>loginIdentityText(cookie.value)).filter(value=>/^[1-9][0-9]{0,31}$/.test(value)));
  const provider_account_id=values.size===1?[...values][0]:'';
  // No authenticated nickname bootstrap path or bound phone has been verified
  // for the existing orders document; neither is inferred from parcel data.
  return {provider_account_id,alias:'',phone_verified_full:'',phone_masked:'',evidence:provider_account_id?'account_cookie':'authenticated_session'};
}
function trackingPresent(value,depth=0){
  if(!value||typeof value!=='object'||depth>12)return false;
  return Object.entries(value).some(([key,item])=>((key==='tracking_number'||key==='trackingNumber')&&typeof item==='string'&&item.trim())||(item&&typeof item==='object'&&trackingPresent(item,depth+1)));
}
function splitList(value){
  for(const candidate of [value?.result,value?.data,value])if(candidate&&Array.isArray(candidate.list))return candidate.list;
  return [];
}
function boundOrder(value,id,required=false){
  if(!value||typeof value!=='object'||Array.isArray(value))return false;
  const values=['order_sn','orderSn'].filter(key=>value[key]!==undefined&&value[key]!==null&&String(value[key])!=='').map(key=>String(value[key]));
  return (!required||values.length>0)&&values.every(value=>value===id);
}
function trackingIdentity(value,id){
  const values=['tracking_number','trackingNumber','tracking_no','waybill_no'].filter(key=>typeof value?.[key]==='string'&&value[key].trim()).map(key=>value[key].trim());
  if(!values.length)return '';
  return new Set(values).size===1&&values[0]!==id&&/^[A-Za-z0-9][A-Za-z0-9_-]{4,79}$/.test(values[0])?values[0]:null;
}
function traceTimestamp(row){
  for(const key of ['display_time','displayTime','time','create_time','createTime','timestamp','time_stamp','timeStamp']){
    const value=row[key];let stamp=NaN;
    if(typeof value==='string'&&/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?$/.test(value)){
      const parts=value.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?/),[,year,month,day,hour,minute,second]=parts;
      const calendar=new Date(Date.UTC(Number(year),Number(month)-1,Number(day)));
      if(calendar.getUTCFullYear()!==Number(year)||calendar.getUTCMonth()!==Number(month)-1||calendar.getUTCDate()!==Number(day)||Number(hour)>23||Number(minute)>59||Number(second||0)>59)continue;
      stamp=Date.parse(value.replace(' ','T')+(/Z$|[+-]\d{2}:?\d{2}$/.test(value)?'':'+08:00'));
    }else if((typeof value==='number'||typeof value==='string'&&/^\d{10,13}$/.test(value))&&Number.isFinite(Number(value))){
      stamp=Number(value)*(Number(value)>100_000_000_000?1:1000);
    }
    if(Number.isFinite(stamp)&&stamp>=946684800000&&stamp<=4133980800000)return stamp;
  }
  return null;
}
const TRACE_TIME_KEYS=Object.freeze(['display_time','displayTime','time','create_time','createTime','timestamp','time_stamp','timeStamp']);
const TRACE_TEXT_KEYS=Object.freeze(['info','text','description','content','desc']);
const TRACE_STATUS_KEYS=Object.freeze(['real_status','realStatus','status','pdd_status','pddStatus']);
const TRACE_CODES=new Set(['GOT','SEND','ARRIVAL','DEPARTURE','OTHER','SIGNED','DELIVERED','IN_CABINET','CREATE','CONFIRM','PRINT','PICK','PAY','PAID','CANCEL']);
const TRACE_KEYS=new Set([...TRACE_TIME_KEYS,...TRACE_TEXT_KEYS,...TRACE_STATUS_KEYS,'order_sn','orderSn','tracking_number','trackingNumber','tracking_no','waybill_no']);
const WITHDRAWAL_TEXT=/已取件|已领取|已取出|已取走|(?:本人|收件人|客户|您|你)已从[^，。；;]{0,24}取[出走]|已.{0,12}取[出走].{0,5}签收/;
const DELIVERED_TEXT=/(?:已|已经)送达|配送(?:已)?完成|(?:已|已经)完成配送|(?:已|已经)?派送成功|(?:已|已经)投递|(?:已|已经)派送至(?:本人|收件人|客户|您|你)/;
const DELIVERY_NEGATIVE=/(?:未|尚未|没有|未能|无法|不能|预计|预估|计划|待|等待|准备|即将|将于|正在).{0,16}(?:送达|完成配送|配送完成|派送成功|投递|派送至)|(?:配送|派送|投递)(?:尚未|未|没有|无法|不能).{0,6}(?:完成|成功)|(?:配送|派送|投递)(?:失败|不成功|未成功)|(?:预计|预估|计划|将于).{0,30}(?:配送(?:已)?完成|派送成功|投递)/;
const TRANSIT_DELIVERY=/(?:(?:已|已经)(?:送达|投递|派送)|(?:已|已经)?(?:到达|派送成功))(?:(?!收件人|本人|客户|您|你)[^，。；;]){0,60}(?:配送站|配送中心|分拣中心|分拨中心|转运中心|网点|营业部|物流中心|处理中心|营业点|营业站|快递营业厅)/;
const SOURCE_DELIVERY_LABELS=new Set(['已送达','配送完成','配送已完成','已完成配送','已派送成功','派送成功','已投递','已派送至本人','已派送至收件人','已派送至客户','DELIVERED']);
const HOME_PLACE_TEXT=/(?:已|已经)放(?:置)?(?:在|至|到)[^，。；;\n]{0,40}?(?:家门口|门口)(?=$|[\s，。；;！!、\]】)）])/g;
const HOME_CONSENT=/(?:客户|收件人|您|你)(?:已)?同意/;
const HOME_UNCONFIRMED=/(?:未经|未征得|未取得|未获得|未获|没有得到)[^，。；;]{0,8}(?:客户|收件人|您|你)(?:的)?同意|(?:客户|收件人|您|你)(?:尚未|未|没有|并未|不|并不)同意|(?:客户|收件人|您|你)(?:已)?同意[吗么?？]|(?:未|尚未|没有|未能|准备|正在|预计|计划|将要|即将).{0,6}(?:已|已经)?放(?:在|至|到|置)|(?:如果|若|如|是否|等待|待).{0,6}(?:客户|收件人|您|你)(?:已)?同意/;
const HOME_OTHER_PLACE=/快递柜|自提柜|柜机|驿站|代收点|服务站|自提点|门卫|保安|前台|中转|转运|分拣|分拨|配送站|配送中心|网点|营业厅|营业部|营业点/;
function unconfirmedHomePlacement(text){return text.includes('门口')&&HOME_UNCONFIRMED.test(text);}
function consentedHomePlacement(text){
  if(!text.includes('门口')||unconfirmedHomePlacement(text))return false;
  const consent=HOME_CONSENT.exec(text);if(!consent||/^[吗么?？]/.test(text.slice(consent.index+consent[0].length)))return false;
  return [...text.matchAll(HOME_PLACE_TEXT)].some(match=>!HOME_OTHER_PLACE.test(match[0]));
}
const STRONG_PHYSICAL_TEXT=new RegExp(WITHDRAWAL_TEXT.source+'|已签收|签收成功|已由[^，。；;]{1,48}签收|(?:已|已经)妥投|本人签收|已揽收|运输中|派送中|配送中|已入库|待取件|'+DELIVERED_TEXT.source);
const WORKFLOW_TEXT=/订单已提交|下单成功|交易成功|订单(?:已)?完成|订单(?:已)?关闭|支付成功|付款成功|商家备货|等待商家发货|订单已取消|确认收货|已收货/;
function orderWorkflowText(text){return WORKFLOW_TEXT.test(text)&&!STRONG_PHYSICAL_TEXT.test(text)&&!consentedHomePlacement(text);}
export function transportTextEvidence(text,stateScope=''){
  // Match the Python parser's text-only precedence. This guards completeness
  // and code requirements; it never rewrites a parcel's delivery status.
  if(typeof text!=='string'||orderWorkflowText(text))return 'unknown';
  if(/拒收|退回|丢失|破损|配送异常|运输异常|配送失败|派送失败|投递失败/.test(text))return 'exception';
  const negative=/(?:未|尚未|没有|非|待|等待|准备|即将).{0,5}(?:本人签收|签收|妥投|取件|领取|取出|取走)|签收(?:失败|未成功|不成功)/.test(text)||DELIVERY_NEGATIVE.test(text)||unconfirmedHomePlacement(text);
  if(/(?:本人|收件人|客户|您|你)已从[^，。；;]{0,24}取[出走]/.test(text)&&!negative)return 'collected';
  const homeDelivery=consentedHomePlacement(text);
  const personalDelivery=(/(?:已|已经)(?:派送至|送达)(?:本人|收件人|客户|您|你)/.test(text)||homeDelivery)&&!negative;
  if(/(?:快递员|揽收员|寄件员|揽件员|派件员|配送员|上门|寄件).{0,8}(?:已)?(?:取件|取走|取出|领取)/.test(text)&&!personalDelivery)return 'in_transit';
  if(stateScope==='courier_collection'&&!negative&&/已取件/.test(text)&&!/本人|收件人|客户|您|你|签收|已取走|已领取/.test(text))return 'in_transit';
  if((WITHDRAWAL_TEXT.test(text)||/本人签收|本人.{0,3}已签收|客户已签收/.test(text))&&!negative)return 'collected';
  const arrival=/(?:已到达|暂存|已存放|已送达|已送至|已投递|已派送(?:成功)?|派送成功|放入|入库)(?:(?!发往|前往|下一站|即将|准备)[^，。；;]){0,80}(?:代收点|驿站|服务站|自提点|快递柜|自提柜|柜机|丰巢)/.test(text);
  // A place name alone cannot turn a carrier completion into storage. Only
  // explicit proxy receipt, waiting or storage instructions require a code.
  const proxy=/代收(?!点)|代签|(?:签收人[:：\s]*|由)[^，。；;]{0,12}(?:门卫|保安|前台)|签收人[:：\s]*[^，。；;]{0,12}代收点/.test(text);
  const waiting=/待取件|待自提|等待领取|等待取件|请取件|请领取|请自提|请自取|等待自提|待自取|(?:请|等待|待).{0,12}(?:取件(?!码)|领取|自提|自取)/.test(text)
    ||/代收点|驿站|快递柜|自提柜|柜机|丰巢/.test(text)&&/(?:收件人|您|客户|请)[^，。；;]{0,8}凭(?:取件码|提货码|码)[^，。；;]{0,50}(?:领取|取件(?!码))/.test(text);
  const signed=/已签收|签收成功|已由[^，。；;]{1,48}签收|(?:已|已经)妥投/.test(text);
  const storage=/已入柜|暂存|已存放|(?:放入|放在|存放在|入库).{0,80}(?:代收点|驿站|服务站|自提点|快递柜|自提柜|柜机|丰巢)|(?:自提柜|快递柜|柜机|丰巢).{0,20}(?:存放|入库)/.test(text)||signed&&text.includes('已入库');
  if(proxy||waiting)return 'pending';
  if(TRANSIT_DELIVERY.test(text)&&!DELIVERY_NEGATIVE.test(text))return 'in_transit';
  if(storage)return 'pending';
  if(/(?:已|已经)派送(?!成功|至(?:本人|收件人|客户|您|你))/.test(text)&&!arrival)return 'in_transit';
  if(/(?:已|正|正在)离开|(?:正|正在)?发往|(?:已|正在)运往|(?:已|正在)到达.{0,45}(?:转运中心|分拨中心|网点)|到达.{0,45}(?:分拣中心|转运中心|分拨中心)|运输中|正在运输|正在转运|派送中|正在派送|配送中|正在配送|派件中|继续派送|已揽收|已揽件|已发货|准备签收/.test(text))return 'in_transit';
  if(signed&&!negative)return 'collected';
  if(arrival)return 'pending';
  if(DELIVERED_TEXT.test(text)&&!negative)return 'collected';
  if(homeDelivery&&!negative)return 'collected';
  return 'unknown';
}
const LATEST_CATEGORY_PATTERNS=Object.freeze({
  signature_text:new RegExp('已签收|签收成功|妥投|'+DELIVERED_TEXT.source),
  withdrawal_text:/已取件|已取走|已领取|已取出|(?:本人|收件人|客户|您|你)已从[^，。；;]{0,24}取[出走]/,
  negative_receipt_text:new RegExp('(?:未|尚未|没有|非|待|等待|准备|即将).{0,5}(?:本人签收|签收|妥投|取件|领取|取出|取走)|签收(?:失败|未成功|不成功)|'+DELIVERY_NEGATIVE.source),
  courier_pickup_text:/(?:快递员|揽收员|寄件员|揽件员|派件员|配送员|上门|寄件).{0,8}(?:已)?(?:取件|取走|取出|领取)/,
  proxy_receipt_text:/签收.{0,30}代收|代收.{0,30}签收|(?:驿站|代收点|服务站|自提点|快递柜|自提柜|柜机|丰巢|门卫|保安|前台).{0,12}(?:签收|代收)|(?:已签收|签收成功|签收人).{0,12}(?:驿站|代收点|服务站|自提点|快递柜|自提柜|柜机|丰巢|门卫|保安|前台)/,
  explicit_waiting_text:/待取件|待自提|等待领取|等待取件|请取件|请领取|请自提|请自取|等待自提|待自取|(?:请|等待|待).{0,12}(?:取件(?!码)|领取|自提|自取)/,
  pickup_code_mention:/取件码|提货码/,
  pickup_place_mention:/驿站|代收点|服务站|自提点|快递柜|自提柜|柜机|丰巢/,
  storage_text:/已入柜|已入库|存放在|暂存|已送至驿站|已到驿站/,
  movement_text:new RegExp('(?:已|正|正在)离开|(?:正|正在)?发往|(?:已|正在)运往|运输中|正在运输|正在转运|派送中|正在派送|配送中|正在配送|派件中|继续派送|已揽收|已揽件|已发货|准备签收|'+TRANSIT_DELIVERY.source),
});
function valueKind(value){return value===undefined?'missing':value===null?'null':Array.isArray(value)?'array':typeof value==='object'?'object':typeof value==='string'?'string':typeof value==='number'?'number':typeof value==='boolean'?'boolean':'other';}
function timeFormat(value){
  if(value===undefined||value===null||value==='')return 'empty';
  if((typeof value==='number'||typeof value==='string'&&/^\d{10,13}$/.test(value))&&Number.isFinite(Number(value)))return Number(value)>100_000_000_000?'epoch_milliseconds':'epoch_seconds';
  if(typeof value!=='string')return 'other';
  if(/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}/.test(value))return 'full_datetime_hyphen';
  if(/^\d{4}\/\d{1,2}\/\d{1,2}[T ]\d{1,2}:\d{2}/.test(value))return 'full_datetime_slash';
  if(/^\d{4}-\d{1,2}-\d{1,2}[T ]\d{1,2}:\d{2}/.test(value))return 'full_datetime_unpadded';
  if(/\d{1,2}:\d{2}/.test(value))return 'partial_datetime';
  return 'other';
}
function traceShape(rows,id,number){
  const shape={type:valueKind(rows)};if(!Array.isArray(rows))return shape;
  shape.row_count=rows.length;shape.truncated=rows.length>2000;
  const objects=rows.slice(0,2000).filter(row=>row&&typeof row==='object'&&!Array.isArray(row));
  shape.object_rows=objects.length;shape.known_keys=[...new Set(objects.flatMap(row=>Object.keys(row).filter(key=>TRACE_KEYS.has(key))))].sort();
  shape.unknown_key_count=objects.reduce((sum,row)=>sum+Object.keys(row).filter(key=>!TRACE_KEYS.has(key)).length,0);
  shape.order_ids_match=objects.every(row=>boundOrder(row,id));shape.tracking_ids_match=objects.every(row=>{const own=trackingIdentity(row,id);return own!==null&&(!own||own===number);});
  shape.time_fields=TRACE_TIME_KEYS.filter(key=>objects.some(row=>Object.hasOwn(row,key))).map(key=>({field:key,
    types:[...new Set(objects.filter(row=>Object.hasOwn(row,key)).map(row=>valueKind(row[key])))].sort(),
    formats:[...new Set(objects.filter(row=>Object.hasOwn(row,key)).map(row=>timeFormat(row[key])))].sort(),
    present_count:objects.filter(row=>Object.hasOwn(row,key)).length,valid_count:objects.filter(row=>traceTimestamp({[key]:row[key]})!==null).length}));
  const codes=objects.map(row=>String(row.real_status??row.realStatus??row.status??row.pdd_status??row.pddStatus??'').toUpperCase());
  shape.status_codes=[...new Set(codes.filter(code=>TRACE_CODES.has(code)))].sort();shape.unknown_status_count=codes.filter(code=>code&&!TRACE_CODES.has(code)).length;
  return shape;
}
export function detailShipmentEvidence(order,raw,id,{split=false,diagnostic=null}={}){
  // A single explicitly bound physical shipment may expose its actual carrier
  // traces in order detail even when no separate shipping response is issued.
  // This is evidence of traces only, never an inference from business success.
  const report={reason:'not_evaluated',contexts:[]},finish=(reason,result=false)=>{report.reason=reason;if(diagnostic&&typeof diagnostic==='object')Object.assign(diagnostic,report);return result;};
  if(split)return finish('split_shipment');if(!boundOrder(order,id,true))return finish('order_binding');
  const detail=diagnosticBody(raw);if(!boundOrder(detail,id,true))return finish('detail_binding');
  const candidates=[],paths=[];
  for(const [value,path] of [[order,'order'],[detail,'detail']]){
    for(const key of ['multi_express_infos','multiExpressInfos'])if(value[key]!=null&&(!Array.isArray(value[key])||value[key].length))return finish('multiple_shipments');
    candidates.push(value);
    paths.push(path);
    for(const key of ['express_info','expressInfo'])if(value[key]!=null){if(!boundOrder(value[key],id))return finish('nested_binding');candidates.push(value[key]);paths.push(path+'.'+key);}
  }
  const identities=candidates.map(value=>trackingIdentity(value,id));
  if(identities.includes(null))return finish('tracking_conflict');
  const numbers=new Set(identities.filter(Boolean));if(numbers.size!==1)return finish(numbers.size?'multiple_tracking':'no_tracking');
  const number=[...numbers][0],physical=/揽收|揽件|运输|转运|派送|配送|派件|到达|送达|投递|离开|已发出|发往|运往|装车|卸车|交接|收寄|出库|分拣|签收|妥投|已取走|已领取|已取出|待取|取件码|提货码|快递柜|驿站|已入柜|已入库/;
  for(let index=candidates.indexOf(detail);index<candidates.length;index++){
    const value=candidates[index],rows=value.traces??value.trace_list??value.traceList;
    const context={path:paths[index],tracking_matches:trackingIdentity(value,id)===number,traces:traceShape(rows,id,number),reason:'no_trace_array'};report.contexts.push(context);
    if(trackingIdentity(value,id)!==number)continue;
    if(!Array.isArray(rows)||!rows.length||rows.length>2000)continue;
    const nodes=[];let invalid=false;
    for(const row of rows){
      if(row&&typeof row==='object'&&row.state_scope==='unmatched_lifecycle')continue;
      if(!boundOrder(row,id)){invalid=true;context.reason='trace_order_binding';break;}
      const own=trackingIdentity(row,id);if(own===null||own&&own!==number){invalid=true;context.reason='trace_tracking_binding';break;}
      const text=['info','text','description','content','desc'].map(key=>typeof row[key]==='string'?row[key].trim():'').find(Boolean)||'';
      if(!text){invalid=true;context.reason='missing_trace_text';break;}
      const code=String(row.real_status??row.realStatus??row.status??row.pdd_status??row.pddStatus??'').toUpperCase();
      if(['CREATE','CONFIRM','PRINT','PICK','PAY','PAID','CANCEL'].includes(code)||orderWorkflowText(text))continue;
      const stamp=traceTimestamp(row);if(stamp===null){invalid=true;context.reason='trace_time_unrecognized';break;}
      // This is already a strictly bound carrier trace array. Its auxiliary
      // notices need not repeat a movement keyword, but cannot themselves
      // prove a physical shipment or establish its newest delivery stage.
      const sourceDelivery=code==='DELIVERED'||['stage','status_desc','statusDesc','status_name','statusName','status_text','statusText'].some(key=>SOURCE_DELIVERY_LABELS.has(row[key])&&(key!=='stage'||row.stage_origin==='source'));
      nodes.push({text,stamp,code,stateScope:row.state_scope,physical:physical.test(text)||WITHDRAWAL_TEXT.test(text)||sourceDelivery||consentedHomePlacement(text)});
    }
    if(invalid||!nodes.length){if(!invalid)context.reason='no_physical_nodes';continue;}
    context.physical_node_count=nodes.filter(node=>node.physical).length;
    context.auxiliary_node_count=nodes.length-context.physical_node_count;
    if(!context.physical_node_count){context.reason='no_physical_nodes';continue;}
    const newest=Math.max(...nodes.map(node=>node.stamp)),latestNodes=nodes.filter(node=>node.stamp===newest);
    const explicitCodes=new Set(['GOT','SEND','ARRIVAL','DEPARTURE','SIGNED','DELIVERED','IN_CABINET']);
    context.latest_text_recognized=latestNodes.every(node=>node.physical);
    context.latest_status_codes=[...new Set(latestNodes.map(node=>node.code).filter(code=>TRACE_CODES.has(code)))].sort();
    context.latest_categories=Object.entries(LATEST_CATEGORY_PATTERNS).filter(([,pattern])=>latestNodes.some(node=>pattern.test(node.text))).map(([name])=>name);
    context.latest_text_states=[...new Set(latestNodes.map(node=>transportTextEvidence(node.text,node.stateScope)))].sort();
    if(latestNodes.some(node=>!node.physical&&!explicitCodes.has(node.code))){context.reason='latest_trace_unrecognized';continue;}
    if(latestNodes.some(node=>transportTextEvidence(node.text,node.stateScope)==='unknown'&&(LATEST_CATEGORY_PATTERNS.negative_receipt_text.test(node.text)||unconfirmedHomePlacement(node.text)))){context.reason='latest_receipt_unconfirmed';continue;}
    const latest=latestNodes[0].text;
    const pending=latestNodes.some(node=>{const state=transportTextEvidence(node.text,node.stateScope);return state==='pending'||state==='unknown'&&(node.code==='IN_CABINET'||/待取|待领|等待.{0,3}领|取件码|提货码|已入柜|已入库|驿站|代收点|快递柜/.test(node.text));});
    const pickup=['pick_code','pickCode','pickup_code','pickupCode'].some(key=>typeof value[key]==='string'&&value[key].trim())||/(?:取件码|提货码)[:：\s]*[A-Za-z0-9-]{3,20}/.test(latest);
    context.reason=pending&&!pickup?'pending_without_code':'qualified';
    if(!pending||pickup)return finish('qualified',true);
  }
  return finish('detail_evidence_incomplete');
}
const DIAGNOSTIC_STAGES=Object.freeze(['待付款','待支付','待发货','待拼单','拼单中','已取消','交易关闭','已退款','退款成功','交易成功','已收货','已完成','虚拟商品','无需物流']);
const DIAGNOSTIC_KEYS=new Set(['order_sn','orderSn','order_goods','orderGoods','shipping_status','shippingStatus','combined_order_status','combinedOrderStatus',
  'order_status_prompt','orderStatusPrompt','status_prompt','statusPrompt','order_prompt','express_info','expressInfo','multi_express_infos','multiExpressInfos',
  'tracking_number','trackingNumber','tracking_no','waybill_no','shipping','shipping_id','shippingId','shipping_name','shippingName','pdd_status','pddStatus','offset',
  'status','traces','trace_list','traceList','order_events','orderEvents','order_logs','orderLogs','data','result','express','lastTrace','prefix','timeLabel','timestamp',
  'traceData','store','cabinetData','pickCode','cabinetInfo','pick_code','pickup_code','pickupCode','station_name','stationName','pickup_address','pickupAddress',
  'code','address','companyName','transferTraces','list']);
const DIAGNOSTIC_CONTAINERS=new Set(['data','result','shipping','express_info','expressInfo','multi_express_infos','multiExpressInfos','express',
  'store','traceData','cabinetData','pickCode','cabinetInfo','list','transferTraces','traces','trace_list','traceList']);
function diagnosticKeys(value){return value&&typeof value==='object'&&!Array.isArray(value)?Object.keys(value).filter(key=>DIAGNOSTIC_KEYS.has(key)).sort():[];}
function diagnosticUnknownKeys(value){return value&&typeof value==='object'&&!Array.isArray(value)?Object.keys(value).filter(key=>!DIAGNOSTIC_KEYS.has(key)).length:0;}
function diagnosticTracks(value,orderSn,path='',depth=0){
  if(!value||typeof value!=='object'||depth>8)return [];
  if(Array.isArray(value))return value.slice(0,15).flatMap(item=>diagnosticTracks(item,orderSn,path+'[]',depth+1)).slice(0,80);
  const output=[];
  for(const key of diagnosticKeys(value)){
    const item=value[key],next=path?path+'.'+key:key;
    if(['tracking_number','trackingNumber','tracking_no','waybill_no'].includes(key)){
      const text=typeof item==='string'?item.trim():'';
      output.push({path:next,type:item===null?'null':Array.isArray(item)?'array':typeof item,nonempty:!!text,
        valid_syntax:/^[A-Za-z0-9][A-Za-z0-9_-]{4,79}$/.test(text),equals_order_id:!!text&&text===orderSn,length:text.length});
    }else if(DIAGNOSTIC_CONTAINERS.has(key)&&item&&typeof item==='object')output.push(...diagnosticTracks(item,orderSn,next,depth+1));
    if(output.length>=80)break;
  }
  return output.slice(0,80);
}
function diagnosticBody(raw){
  if(!raw||typeof raw!=='object'||Array.isArray(raw))return {};
  for(const key of ['data','result'])if(raw[key]&&typeof raw[key]==='object'&&!Array.isArray(raw[key]))return raw[key];
  return raw;
}
export function captureDiagnostic(bundle){
  // Only structural metadata is cached. Never retain the raw capture, IDs,
  // tracking values, descriptions, browser state, query cursors or page text.
  const orders=Array.isArray(bundle.orders)?bundle.orders:[],details=Array.isArray(bundle.details)?bundle.details:[],shipments=Array.isArray(bundle.shipments)?bundle.shipments:[];
  const detailMap=new Map(details.map(entry=>[entry.order_sn,diagnosticBody(entry.raw)])),shipping=new Set(shipments.filter(entry=>entry.kind==='shipping').map(entry=>entry.order_sn)),groups=new Map();
  for(const order of orders){
    const id=String(order.order_sn??order.orderSn??'');if(shipping.has(id))continue;
    const detail=detailMap.get(id)||{},texts=[order,detail].flatMap(value=>['order_status_prompt','orderStatusPrompt','status_prompt','statusPrompt','order_prompt'].map(key=>typeof value[key]==='string'?value[key]:''));
    const shape={has_detail:detailMap.has(id),has_split:shipments.some(entry=>entry.kind==='split'&&entry.order_sn===id),
      order_keys:diagnosticKeys(order),detail_keys:diagnosticKeys(detail),
      order_unknown_key_count:diagnosticUnknownKeys(order),detail_unknown_key_count:diagnosticUnknownKeys(detail),
      status_terms:DIAGNOSTIC_STAGES.filter(term=>texts.some(text=>text.includes(term))),
      order_tracking_fields:diagnosticTracks(order,id),detail_tracking_fields:diagnosticTracks(detail,id)};
    shape.detail_transport={};shape.detail_transport_evidence=detailShipmentEvidence(order,detail,id,{split:shape.has_split,diagnostic:shape.detail_transport});
    const key=JSON.stringify(shape),previous=groups.get(key);if(previous)previous.count++;else groups.set(key,{count:1,...shape});
  }
  const allowed={pagination_stop:new Set(['not_finished','explicit_end','order_limit','time_budget','scroll_stalled','cursor_stalled','page_limit','unconfirmed']),detail_stop:new Set(['not_started','complete','missing_responses','time_budget','network_error','unconfirmed'])};
  const coverage={};for(const [key,values]of Object.entries(allowed))if(values.has(bundle.coverage?.[key]))coverage[key]=bundle.coverage[key];
  for(const key of ['orders_observed','details_attempted','detail_orders_observed','shipping_orders_observed','detail_shipping_equivalent_orders','shipping_unconfirmed_orders'])if(Number.isSafeInteger(bundle.coverage?.[key])&&bundle.coverage[key]>=0)coverage[key]=bundle.coverage[key];
  const stamp=typeof bundle.captured_at==='string'&&bundle.captured_at.length<=40?Date.parse(bundle.captured_at):NaN;
  return {schema_version:1,captured_at:Number.isFinite(stamp)?new Date(stamp).toISOString():null,
    generation:Number.isSafeInteger(bundle.generation)&&bundle.generation>=0?bundle.generation:null,
    authenticated:bundle.authenticated===true,complete:bundle.complete===true,
    counts:{orders:orders.length,detail_orders:detailMap.size,shipping_orders:shipping.size,orders_without_shipping:orders.filter(order=>!shipping.has(String(order.order_sn??order.orderSn??''))).length},
    coverage,missing_shipping_groups:[...groups.values()].slice(0,100),groups_truncated:groups.size>100};
}
function rotationState(value){
  const valid=id=>typeof id==='string'&&(/^[A-Za-z0-9_-]{1,100}$/.test(id)||id==='');
  return value?.version===1&&Number.isInteger(value.turn)&&value.turn>=0&&value.turn<3&&valid(value.priority_after)&&valid(value.history_after)
    ?{version:1,turn:value.turn,priority_after:value.priority_after,history_after:value.history_after}
    :{version:1,turn:0,priority_after:'',history_after:''};
}
export function detailPlan(orders,previous){
  // Business status selects reading priority only, never parcel delivery state.
  const priority=[],history=[];let state=rotationState(previous);
  for(const order of orders){
    const id=String(order?.order_sn??order?.orderSn??'');if(!/^[A-Za-z0-9_-]{1,100}$/.test(id))continue;
    const text=String(order.order_status_prompt??order.orderStatusPrompt??order.status_prompt??order.statusPrompt??'');
    (/已完成|交易成功|已收货|已取消|已退款|交易关闭/.test(text)?history:priority).push(id);
  }
  const rotate=(ids,after)=>{const index=ids.indexOf(after);return index<0?ids:ids.slice(index+1).concat(ids.slice(0,index+1));};
  const queues={priority:rotate(priority,state.priority_after),history:rotate(history,state.history_after)},entries=[];
  while(queues.priority.length||queues.history.length){
    let lane=state.turn===2?'history':'priority';if(!queues[lane].length)lane=lane==='priority'?'history':'priority';
    const id=queues[lane].shift();state={...state,turn:(state.turn+1)%3,[lane+'_after']:id};
    entries.push({id,next:{...state}});
  }
  return entries;
}
export class BrowserAccounts {
  constructor(profiles,options={}){
    this.profiles=profiles;this.accounts=new Map();this.challenges=new Map();this.activeLogin=new Map();this.syncDiagnostics=new Map();
    this.clock=options.clock||Date.now;this.ttl=options.ttl||900000;this.maxContexts=options.maxContexts??3;
    this.lifecycle=new BrowserLifecycle({launch:options.launch,clock:this.clock,idleMs:options.browserIdleMs??15000,maxContexts:this.maxContexts});
    this.syncBudget=options.syncBudget||90000;this.maxPages=options.maxPages||30;this.maxOrders=options.maxOrders||300;
    this.qrWait=options.qrWait??6000;
  }
  async engine(){
    return this.lifecycle.engine;
  }
  resources(){return {...this.lifecycle.resources(),pdd_saved_accounts_loaded:this.accounts.size,
    pdd_active_login_challenges:[...this.challenges.values()].filter(challenge=>!challenge.confirmed).length,
    pdd_diagnostics_cached:this.syncDiagnostics.size};}
  diagnostic(id){
    accountId(id);const value=this.syncDiagnostics.get(id);
    if(!value)throw new WorkerError('not_available','此账号还没有可读取的正常查询结构摘要。',404);
    return structuredClone(value);
  }
  async metadata(){
    // New authorizations use Playwright's normal desktop browser identity. Saved
    // account metadata remains unchanged in newContext(saved).
    return {viewport:{...VIEWPORT},locale:'zh-CN',timezoneId:'Asia/Shanghai',deviceScaleFactor:1};
  }
  async newContext(saved=null,contextOptions={}){
    const browser=await this.engine(),metadata=saved?.metadata||await this.metadata();
    const context=await browser.newContext({...metadata,...saved?{storageState:saved.storage_state}:{},...contextOptions});
    try{
      if(saved?.session_storage?.length)await context.addInitScript(({entries})=>{
        const own=entries.find(entry=>entry.origin===window.location.origin);
        if(own)for(const [key,value]of Object.entries(own.values||{}))window.sessionStorage.setItem(key,value);
      },{entries:saved.session_storage});
      const page=await context.newPage();page.setDefaultTimeout(10000);page.setDefaultNavigationTimeout(20000);
      return {context,page,metadata};
    }catch(error){await context.close().catch(()=>{});throw error;}
  }
  async account(id){
    accountId(id);
    if(!this.accounts.has(id))this.accounts.set(id,{id,generation:0,context:null,page:null,metadata:null,loaded:false,queue:Promise.resolve()});
    const account=this.accounts.get(id);
    if(!account.loadPromise)account.loadPromise=(async()=>{
      const saved=await this.profiles.load(id);
      if(saved){account.generation=saved.generation;account.savedProfile=saved;account.metadata=saved.metadata;account.detailRotation=rotationState(saved.detail_rotation);account.verified=true;}
      account.loaded=true;return account;
    })().catch(error=>{this.accounts.delete(id);throw error;});
    return account.loadPromise;
  }
  async restoreContext(account,contextOptions={}){
    if(account.context&&account.page&&!account.page.isClosed?.())return;
    if(!account.verified||!account.savedProfile)throw new WorkerError('auth_expired','此账号尚未在官方页面完成授权。',401);
    if(account.context)await this.releaseAccountContext(account);
    Object.assign(account,await this.newContext(structuredClone(account.savedProfile),contextOptions));
  }
  async releaseAccountContext(account,expected=null){
    const context=account.context;
    if(!context||expected&&context!==expected)return;
    account.context=null;account.page=null;
    await context.close().catch(()=>{});
  }
  async save(account,rotation=account.detailRotation,{isCurrent=null}={}){
    const storage_state=await account.context.storageState({indexedDB:true}),session_storage=[];
    for(const page of account.context.pages()){
      try {
        const origin=new URL(page.url()).origin;if(origin!==OFFICIAL_ORIGIN)continue;
        const values=await page.evaluate(()=>Object.fromEntries(Object.entries(window.sessionStorage)));
        const previous=session_storage.find(item=>item.origin===origin);if(previous)previous.values=values;else session_storage.push({origin,values});
      }catch { /* An unloaded page has no session storage to persist. */ }
    }
    const detail_rotation=rotationState(rotation);
    const snapshot={version:1,account_id:account.id,generation:account.generation,metadata:account.metadata,storage_state,session_storage,detail_rotation,saved_at:new Date().toISOString()};
    if(isCurrent)await this.profiles.saveGuarded(account.id,snapshot,isCurrent);
    else await this.profiles.save(account.id,snapshot);
    account.savedProfile=snapshot;
    account.detailRotation=detail_rotation;
  }
  watch(context,capture){
    const relevant=request=>{
      const endpoint=classifyEndpoint(request.url());if(!endpoint)return false;
      return (endpoint.kind==='list'||endpoint.kind==='detail')?request.method()==='POST':request.method()==='GET';
    };
    const requested=request=>{if(relevant(request))capture.requests.add(request);};
    const finished=request=>capture.requests.delete(request);
    const failed=request=>{if(capture.requests.delete(request))capture.recordFailure(new WorkerError('network_error','拼多多订单请求未完整完成，原有记录已保留。'));};
    const listener=response=>{
      const endpoint=classifyEndpoint(response.url());if(!endpoint)return;
      const request=response.request(),method=request.method();
      if((endpoint.kind==='list'||endpoint.kind==='detail')?method!=='POST':method!=='GET')return;
      const task=(async()=>{
        try{
          const status=response.status();
          if(status<200||status>=300){capture.accept(endpoint,status,null);return;}
          const bytes=await bounded(response.body(),10000);
          if(bytes.length>3_000_000)throw new WorkerError('schema','拼多多单次响应超过采集上限。');
          let body;try{body=JSON.parse(bytes.toString('utf8'));}catch{throw new WorkerError('schema','拼多多返回了非 JSON 订单响应，未当作空列表。');}
          let post={};try{post=request.postDataJSON()||{};}catch{}
          let order=endpoint.order_sn;
          if(!order){try{order=new URL(request.headers().referer).searchParams.get('order_sn')||'';}catch{}}
          capture.accept({...endpoint,...order?{order_sn:order}:{}},status,body,post);
        }catch(error){capture.recordFailure(error instanceof WorkerError?error:new WorkerError('upstream_error','拼多多页面响应未完整读取。'));}
      })();
      capture.pending.add(task);task.finally(()=>capture.pending.delete(task));
    };
    context.on('request',requested);context.on('requestfinished',finished);context.on('requestfailed',failed);context.on('response',listener);
    return ()=>{context.off('request',requested);context.off('requestfinished',finished);context.off('requestfailed',failed);context.off('response',listener);};
  }
  async drain(capture){
    const finished=await until(()=>capture.requests.size===0&&capture.pending.size===0,12000);
    if(!finished)throw deadlineError();
  }
  fail(capture){const error=capture.failure();if(error)throw error;}
  async goto(page,url,remaining=20000){
    const target=officialPage(url);if(!target)throw new WorkerError('invalid_input','只允许访问已确认的拼多多官方只读页面。',400);
    try{await page.goto(target,{waitUntil:'domcontentloaded',timeout:Math.max(1,Math.min(20000,remaining))});}
    catch{throw new WorkerError('network_error','拼多多官方页面未在限定时间内打开，旧会话已保留。',504);}
  }
  async captureDocument(page,capture,kind,orderSn=''){
    // Read only the official page's known server-rendered parcel structures.
    // This path never advances CaptureBundle.lastValidList or proves login.
    let current;try{current=new URL(page.url());}catch{return null;}
    const wanted=kind==='list'?'/orders.html':kind==='detail'?'/order.html':'/goods_express.html';
    if(current.origin!==OFFICIAL_ORIGIN||current.pathname!==wanted||kind!=='list'&&current.searchParams.get('order_sn')!==orderSn)return null;
    let value;
    try{value=await bounded(page.evaluate(({kind})=>{
      const raw=window.rawData;
      if(kind==='list'){
        const store=raw?.ordersStore;
        return store?{type:store.type,useV4Api:store.useV4Api,orders:store.orders}:null;
      }
      if(kind==='detail')return raw?.data||null;
      const store=raw?.store;return store?{traceData:store.traceData,cabinetData:store.cabinetData}:null;
    },{kind}),1500);}catch{return null;}
    return kind==='list'?capture.acceptBootstrap(value,current.href):capture.acceptDocument(kind,orderSn,value,current.href);
  }
  async openQrLogin(challenge){
    challenge.mode='web';challenge.qr_status='unavailable';
    const end=Date.now()+Math.min(6000,Math.max(1,this.qrWait)),remaining=()=>Math.max(1,end-Date.now());
    try{
      const current=new URL(challenge.page.url());
      if(current.origin!==OFFICIAL_ORIGIN||current.pathname!=='/login.html')return;
      // Select only the official QR entry. Never accept terms, send SMS or
      // interact with verification controls as part of preparing this page.
      const entry=challenge.page.getByText('扫码登录',{exact:true}).first();
      await entry.waitFor({state:'visible',timeout:remaining()});
      await entry.click({timeout:remaining()});
      // Opening the popup does not prove that an actual QR has loaded.
      challenge.qr_status='loading';
      do{
        const result=await bounded(this.qrContent(challenge),remaining());
        if(result.status==='ready'){challenge.mode='qr';challenge.qr_status='ready';challenge.qrOffered=true;return;}
        challenge.qr_status=result.status;
        if(result.status==='failed')break;
        if(Date.now()<end)await wait(Math.min(100,remaining()));
      }while(Date.now()<end);
    }catch{ /* The same isolated page remains available for manual login. */ }
  }
  async qrContent(challenge){
    const current=new URL(challenge.page.url());
    if(current.origin!==OFFICIAL_ORIGIN||current.pathname!=='/login.html')return {status:'unavailable'};
    const containers=challenge.page.locator('.qr-code-login-container');
    if(await containers.count()!==1)return {status:'unavailable'};
    const container=containers.first();if(!await container.isVisible())return {status:'unavailable'};
    const snapshot=await container.evaluate(element=>{
      const content=element.querySelector('.qr-code-login-content')?.textContent?.replace(/\s+/g,'')||'';
      const text=element.textContent?.replace(/\s+/g,'')||'';
      const images=element.querySelectorAll('img.qr-code-box'),image=images.length===1?images[0]:null;
      const box=image?.getBoundingClientRect(),style=image?getComputedStyle(image):null;
      return {official:content.includes('在原设备上打开拼多多APP')&&content.includes('扫描下方二维码'),
        loading:text.includes('二维码加载中'),failed:/二维码(?:已失效|已过期|加载失败|生成失败)|获取二维码失败/.test(text),
        complete:!!image?.complete&&!!box&&box.width>0&&box.height>0&&style?.display!=='none'&&style?.visibility!=='hidden',
        width:image?.naturalWidth||0,height:image?.naturalHeight||0,src:image?.getAttribute('src')||''};
    });
    if(snapshot.failed)return {status:'failed'};
    const png=qrPng(snapshot);return png?{status:'ready',png}:{status:snapshot.loading?'loading':'unavailable'};
  }
  async login(id){
    accountId(id);await this.cleanup();
    const account=await this.account(id);
    return serial(account,async()=>{
    if(this.lifecycle.contexts.size>=this.maxContexts&&!this.activeLogin.has(id))throw new WorkerError('busy','当前浏览器账号数量已达上限，请稍后再试。',409);
    const previous=this.activeLogin.get(id);if(previous)await this.closeChallenge(previous);
    const temporary=await this.newContext(),challengeId=randomBytes(24).toString('hex');
    const challenge={id:challengeId,accountId:id,baseGeneration:account.generation,...temporary,createdAt:this.clock(),queue:Promise.resolve(),capture:new CaptureBundle(id,account.generation),confirmed:false};
    challenge.detach=this.watch(challenge.context,challenge.capture);this.challenges.set(challengeId,challenge);this.activeLogin.set(id,challengeId);
    // `from` is the official login page's normal success destination. Without
    // it the official QR flow defaults to index.html, which has no order list.
    const loginUrl=OFFICIAL_ORIGIN+'/login.html?from='+encodeURIComponent(OFFICIAL_ORIGIN+'/orders.html?type=0');
    try{await this.goto(challenge.page,loginUrl);}catch(error){await this.closeChallenge(challengeId);throw error;}
    await this.openQrLogin(challenge);
    return {challenge_id:challengeId,status:'pending',mode:challenge.mode,qr_status:challenge.qr_status,
      message:challenge.mode==='qr'?'请使用原设备上的拼多多 App 扫描官方二维码并确认登录。':challenge.qr_status==='loading'?'已打开官方扫码入口，二维码尚在加载；可稍后刷新或使用网页登录。':'官方扫码入口暂未就绪，请在官方页面手动选择登录方式。',
      viewport:{...challenge.metadata.viewport},expires_in:Math.floor(this.ttl/1000)};
    });
  }
  async challenge(id){
    if(typeof id!=='string'||!/^[0-9a-f]{48}$/.test(id))throw new WorkerError('expired','登录会话不存在或已结束。',404);
    const challenge=this.challenges.get(id);
    if(!challenge||this.clock()-challenge.createdAt>this.ttl){if(challenge)await this.closeChallenge(id);throw new WorkerError('expired','登录会话已过期，请重新打开此账号登录。',410);}
    return challenge;
  }
  async frame(id){
    const challenge=await this.challenge(id);
    return serial(challenge,async()=>{if(challenge.confirmed)throw new WorkerError('confirmed','此账号已完成登录，请返回包裹清单。',409);return challenge.page.screenshot({type:'png',timeout:10000});});
  }
  async qrFrame(id){
    const challenge=await this.challenge(id);
    return serial(challenge,async()=>{
      if(challenge.confirmed)throw new WorkerError('confirmed','此账号已完成登录，请返回包裹清单。',409);
      const result=await this.qrContent(challenge);challenge.qr_status=result.status;challenge.mode=result.status==='ready'?'qr':'web';
      if(result.status!=='ready')throw new WorkerError('incomplete','官方二维码尚未就绪或已失效，请刷新二维码画面或使用网页登录。',409);
      challenge.qrOffered=true;
      return result.png;
    });
  }
  async input(id,input){
    validateInput(input);const challenge=await this.challenge(id);
    return serial(challenge,async()=>{
      if(challenge.confirmed)throw new WorkerError('confirmed','此账号已完成登录。',409);
      if(challenge.prepared)throw new WorkerError('identity_required','请先确认已识别的平台账号归属；如需更换登录，请重新打开登录画面。',409);
      const page=challenge.page;
      if(input.kind==='click')await page.mouse.click(input.x,input.y);
      if(input.kind==='type')await page.keyboard.insertText(input.text);
      if(input.kind==='key')await page.keyboard.press(input.key);
      if(input.kind==='drag'){await page.mouse.move(input.from.x,input.from.y);await page.mouse.down();try{await page.mouse.move(input.to.x,input.to.y,{steps:16});}finally{await page.mouse.up();}}
      return {ok:true,status:'pending'};
    });
  }
  async check(id,{prepare=false}={}){
    const challenge=await this.challenge(id);
    return serial(challenge,async()=>{
      if(challenge.confirmed)return this.committedResult(challenge);
      if(this.activeLogin.get(challenge.accountId)!==id)throw new WorkerError('stale_generation','此登录页面已被该账号的新登录替代。',409);
      const current=new URL(challenge.page.url());
      const freshList=()=>challenge.capture.validList()&&!challenge.capture.failures.some(error=>error.observed>challenge.capture.lastValidList);
      if(!freshList()&&current.origin===OFFICIAL_ORIGIN&&['/personal.html','/orders.html','/index.html'].includes(current.pathname)){
        const before=challenge.capture.observation;
        await this.goto(challenge.page,OFFICIAL_ORIGIN+'/orders.html?type=0');
        await until(()=>challenge.capture.observation>before,12000);await this.drain(challenge.capture);
      }
      const failure=challenge.capture.failures.find(error=>error.observed>challenge.capture.lastValidList);
      if(failure){
        if(!['auth_expired','verification_required'].includes(failure.kind))throw failure;
        return {authenticated:false,status:failure.kind==='auth_expired'?'pending':'verification_required',message:failure.message};
      }
      if(!challenge.capture.validList()){
        const result={authenticated:false,status:'pending',message:'尚未取得有效的官方订单响应，请在画面内完成登录与必要验证。'};
        if(challenge.qrOffered||challenge.mode==='qr'){
          // A decoded image can remain underneath an official failure overlay.
          // Report that presentation state without refreshing or treating it as
          // authentication evidence. Captured auth/verification errors above
          // always take precedence over this optional DOM read.
          try{challenge.qr_status=(await bounded(this.qrContent(challenge),1000)).status;}
          catch{challenge.qr_status='unavailable';}
          result.qr_status=challenge.qr_status;
        }
        return result;
      }
      const account=await this.account(challenge.accountId);
      const result=await serial(account,async()=>{
        if(account.generation!==challenge.baseGeneration||this.activeLogin.get(challenge.accountId)!==id)throw new WorkerError('stale_generation','此账号已有更新授权，旧登录结果未覆盖新会话。',409);
        const identity=await pddLoginIdentity(challenge.context);
        if(challenge.prepared&&JSON.stringify(identity)!==JSON.stringify(challenge.accountIdentity))throw new WorkerError('stale_generation','实际登录账号已变化，请重新识别后确认归属。',409);
        challenge.prepared=true;challenge.accountIdentity=identity;
        return {authenticated:true,status:'identity_required',account_id:account.id,base_generation:challenge.baseGeneration,account_identity:structuredClone(identity),message:'已识别官方登录，请核对平台账号后确认归属。'};
      });
      return prepare?result:this.commitPrepared(challenge,challenge.accountId);
    });
  }
  committedResult(challenge){
    const target=this.accounts.get(challenge.committedAccountId);
    if(!target||target.generation!==challenge.committedGeneration||target.savedProfile?.generation!==challenge.committedGeneration)throw new WorkerError('stale_generation','此授权结果已有更新，未返回旧会话绑定。',409);
    return {authenticated:true,status:'confirmed',account_id:challenge.committedAccountId,generation:challenge.committedGeneration,
      account_identity:structuredClone(challenge.accountIdentity),message:'授权会话已加密保存。'};
  }
  async commitPrepared(challenge,destination){
    accountId(destination);
    if(challenge.confirmed){
      if(destination!==challenge.committedAccountId)throw new WorkerError('stale_generation','此登录已绑定其他账号，不能重复移动。',409);
      return this.committedResult(challenge);
    }
    if(!challenge.prepared)throw new WorkerError('identity_required','请先识别实际登录账号，再确认归属。',409);
    const source=await this.account(challenge.accountId),target=destination===source.id?source:await this.account(destination);
    // Stable lock order protects concurrent source/destination commits without
    // changing the original account until the encrypted candidate write succeeds.
    const holders=[...new Set([source,target])].sort((left,right)=>left.id.localeCompare(right.id));
    const lock=(index,task)=>index===holders.length?task():serial(holders[index],()=>lock(index+1,task));
    return lock(0,async()=>{
      if(source.generation!==challenge.baseGeneration||this.activeLogin.get(source.id)!==challenge.id||!this.challenges.has(challenge.id))throw new WorkerError('stale_generation','此账号已有更新授权，旧登录结果未覆盖新会话。',409);
      if(target!==source&&(target.generation!==0||target.verified||target.context||this.activeLogin.has(target.id)))throw new WorkerError('stale_generation','目标账号已有授权或正在登录，未覆盖其会话。',409);
      const failure=challenge.capture.failures.find(error=>error.observed>challenge.capture.lastValidList);
      if(failure)throw failure;
      if(!challenge.capture.validList())throw new WorkerError('auth_expired','尚未取得有效官方订单响应，未保存登录。',401);
      const current=new URL(challenge.page.url());
      if(current.origin!==OFFICIAL_ORIGIN||!['/personal.html','/orders.html','/order.html','/goods_express.html','/index.html'].includes(current.pathname))throw new WorkerError('verification_required','请先在官方画面完成当前登录与必要验证。',409);
      const identity=await pddLoginIdentity(challenge.context);
      if(JSON.stringify(identity)!==JSON.stringify(challenge.accountIdentity))throw new WorkerError('stale_generation','实际登录账号已变化，请重新识别后确认归属。',409);
      const candidate={id:target.id,generation:target.generation+1,context:challenge.context,page:challenge.page,metadata:challenge.metadata,detailRotation:null};
      await this.save(candidate);const old=target.context;
      Object.assign(target,candidate,{verified:true});this.syncDiagnostics.delete(target.id);
      challenge.confirmed=true;challenge.committedAccountId=target.id;challenge.committedGeneration=target.generation;challenge.detach();
      this.activeLogin.delete(source.id);if(old)await old.close().catch(()=>{});
      const result=this.committedResult(challenge);
      // The encrypted generation, not a live Chromium page, owns a confirmed
      // authorization. Poll/commit replay returns the saved proof until ACK;
      // frame/input already reject confirmed challenges without touching DOM.
      await this.releaseAccountContext(target,challenge.context);
      challenge.context=null;challenge.page=null;challenge.capture=null;challenge.detach=null;
      return result;
    });
  }
  async commit(id,{destination_account_id}={}){
    accountId(destination_account_id);const challenge=await this.challenge(id);
    return serial(challenge,()=>this.commitPrepared(challenge,destination_account_id));
  }
  async finish(id){
    const challenge=await this.challenge(id);
    return serial(challenge,async()=>{if(!challenge.confirmed)throw new WorkerError('identity_required','登录尚未确认保存。',409);await this.closeChallenge(id);return {ok:true};});
  }
  async sync(id,version){
    generation(version);const account=await this.account(id);
    return serial(account,async()=>{
      if(version!==account.generation)throw new WorkerError('stale_generation','浏览器会话版本已变化，请使用该账号新授权。',409);
      await this.restoreContext(account);
      const syncContext=account.context,syncPage=account.page;
      const capture=new CaptureBundle(id,version),detach=this.watch(account.context,capture),pager=new PaginationEvidence(),warnings=[];
      const started=Date.now(),end=started+this.syncBudget,paginationEnd=started+Math.floor(this.syncBudget/3),remaining=()=>{const value=end-Date.now();if(value<=0)throw deadlineError();return value;};
      let processed=0,detailsComplete=true,listStop='not_finished',detailStop='not_started',attempted=0,inDetails=false,detailEquivalent=0,shippingUnconfirmed=0,rotation=rotationState(account.detailRotation);
      const result=async complete=>{
        const bundle=capture.result(complete,warnings);
        // Only an actual authenticated capture reaches this branch. Identity
        // is optional metadata and must not turn a cookie read into a query.
        try{bundle.account_identity=await pddLoginIdentity(account.context);}catch{}
        bundle.coverage={pagination_stop:pager.complete&&!pager.stalled?'explicit_end':listStop,
          detail_stop:detailStop,orders_observed:bundle.orders.length,details_attempted:attempted,
          detail_orders_observed:new Set(bundle.details.map(item=>item.order_sn)).size,
          shipping_orders_observed:new Set(bundle.shipments.filter(item=>item.kind==='shipping').map(item=>item.order_sn)).size,
          detail_shipping_equivalent_orders:detailEquivalent,shipping_unconfirmed_orders:shippingUnconfirmed};
        this.syncDiagnostics.set(id,captureDiagnostic(bundle));
        return bundle;
      };
      try{
        await this.goto(account.page,OFFICIAL_ORIGIN+'/orders.html?type=0',remaining());
        await this.captureDocument(account.page,capture,'list');if(capture.bootstrap)pager.addBootstrap(capture.bootstrap);
        await until(()=>capture.validList()||capture.failure(),Math.min(12000,remaining()));await this.drain(capture);this.fail(capture);
        if(!capture.validList())throw new WorkerError('verification_required','官方页面未返回可确认的订单列表，请为此账号打开登录画面核对。',409);
        for(let round=0;round<this.maxPages;round++){
          for(const entry of capture.entries.filter(entry=>entry.kind==='list'&&entry.sequence>processed)){pager.add(entry);processed=Math.max(processed,entry.sequence);}
          this.fail(capture);if(pager.complete||pager.stalled)break;
          if(pager.seenOrders.size>=this.maxOrders){listStop='order_limit';warnings.push('本轮订单达到采集上限，未声称完整历史。');break;}
          if(Date.now()>=paginationEnd){listStop='time_budget';warnings.push('本轮先查询已取得订单的物流详情，历史分页保留为部分结果。');break;}
          const before=capture.listSequence;
          await account.page.mouse.wheel(0,Math.max(844,VIEWPORT.height));
          await account.page.evaluate(()=>window.scrollTo(0,Math.max(document.documentElement.scrollHeight,document.body?.scrollHeight||0)));
          const advanced=await until(()=>capture.listSequence>before||capture.failure(),Math.min(5000,Math.max(1,paginationEnd-Date.now()),remaining()));await this.drain(capture);this.fail(capture);
          if(!advanced&&capture.listSequence===before){listStop='scroll_stalled';warnings.push('自然滚动未返回下一页或明确结束，保留为部分结果。');break;}
        }
        if(pager.stalled){listStop='cursor_stalled';warnings.push('订单分页未推进，未把重复页面当作完整结果。');}
        if(!pager.complete&&listStop==='not_finished')listStop='page_limit';
        if(!pager.complete)warnings.push('尚未取得明确分页结束证据。');
        const observed=capture.result(false).orders,byId=new Map(observed.map(order=>[String(order.order_sn??order.orderSn),order]));
        const ordered=[...pager.seenOrders].slice(0,this.maxOrders).map(id=>byId.get(id)).filter(Boolean);
        inDetails=true;detailStop='complete';
        for(const item of detailPlan(ordered,rotation)){
          const orderSn=item.id;
          if(!/^[A-Za-z0-9_-]{1,100}$/.test(orderSn)){detailsComplete=false;warnings.push('有订单编号格式待核对，未生成替代运单。');continue;}
          const budget=remaining();rotation=item.next;attempted++;await this.goto(account.page,OFFICIAL_ORIGIN+'/order.html?order_sn='+encodeURIComponent(orderSn),budget);
          await this.captureDocument(account.page,capture,'detail',orderSn);
          await until(()=>capture.entries.some(entry=>entry.kind==='detail'&&entry.order_sn===orderSn)||capture.failure(),Math.min(5000,remaining()));await this.drain(capture);this.fail(capture);
          const detail=capture.entries.filter(entry=>entry.kind==='detail'&&entry.order_sn===orderSn).at(-1);
          if(!detail){detailsComplete=false;detailStop='missing_responses';warnings.push('部分订单未取得官方详情响应。');continue;}
          const order=byId.get(orderSn);
          const needsShipping=trackingPresent(order)||trackingPresent(detail.data);
          const links=await account.page.locator('a[href]').evaluateAll(anchors=>anchors.map(anchor=>anchor.href));
          const shippingLinks=links.map(officialPage).filter(Boolean).filter(link=>new URL(link).pathname==='/goods_express.html'&&new URL(link).searchParams.get('order_sn')===orderSn);
          let visited=0;const seenLinks=new Set();
          const visitShipping=async link=>{if(seenLinks.has(link)||visited>=12)return;seenLinks.add(link);visited++;remaining();await this.goto(account.page,link,remaining());await this.captureDocument(account.page,capture,'shipping',orderSn);await until(()=>capture.entries.some(entry=>['shipping','split'].includes(entry.kind)&&entry.order_sn===orderSn)||capture.failure(),Math.min(5000,remaining()));await this.drain(capture);this.fail(capture);};
          for(const link of shippingLinks)await visitShipping(link);
          if(!shippingLinks.length&&!capture.entries.some(entry=>entry.kind==='shipping'&&entry.order_sn===orderSn)){
            const button=account.page.getByText('查看物流',{exact:true}).first();
            if(await button.count()){
              await button.click({timeout:5000});
              await until(()=>new URL(account.page.url()).pathname==='/goods_express.html'||capture.entries.some(entry=>['shipping','split'].includes(entry.kind)&&entry.order_sn===orderSn)||capture.failure(),Math.min(5000,remaining()));
              if(new URL(account.page.url()).pathname==='/goods_express.html'){
                if(account.page.waitForLoadState)await account.page.waitForLoadState('domcontentloaded',{timeout:Math.min(5000,remaining())});
                await this.captureDocument(account.page,capture,'shipping',orderSn);
              }
              await until(()=>capture.entries.some(entry=>['shipping','split'].includes(entry.kind)&&entry.order_sn===orderSn)||capture.failure(),Math.min(5000,remaining()));await this.drain(capture);this.fail(capture);
            }
          }
          const splitButton=account.page.getByText(/共\s*(?:[2-9]|[1-9]\d+)\s*个包裹|查看全部包裹/).first(),splitAdvertised=!!(await splitButton.count());
          if(splitAdvertised){await splitButton.click({timeout:5000});await until(()=>capture.entries.some(entry=>entry.kind==='split'&&entry.order_sn===orderSn)||capture.failure(),Math.min(4000,remaining()));await this.drain(capture);this.fail(capture);}
          const packages=capture.entries.filter(entry=>entry.kind==='split'&&entry.order_sn===orderSn).flatMap(entry=>splitList(entry.data));
          for(const packet of packages){const link=officialPage(new URL(String(packet?.jump_url||''),OFFICIAL_ORIGIN).href);if(link&&new URL(link).pathname==='/goods_express.html')await visitShipping(link);}
          if(needsShipping&&!capture.entries.some(entry=>entry.kind==='shipping'&&entry.order_sn===orderSn)){
            if(detailShipmentEvidence(order,detail.data,orderSn,{split:splitAdvertised||capture.entries.some(entry=>entry.kind==='split'&&entry.order_sn===orderSn)}))detailEquivalent++;
            else{shippingUnconfirmed++;detailsComplete=false;detailStop='missing_responses';warnings.push('部分真实运单未取得物流详情，未补造轨迹。');}
          }
          if(splitAdvertised&&!capture.entries.some(entry=>entry.kind==='split'&&entry.order_sn===orderSn)){detailsComplete=false;detailStop='missing_responses';warnings.push('拆包物流尚未逐一确认，保留为部分结果。');}
          if(packages.length>12||packages.some(packet=>!packet.jump_url)){detailsComplete=false;detailStop='missing_responses';warnings.push('拆包物流尚未逐一确认，保留为部分结果。');}
        }
        // Resolve known relevant requests before detaching. A late verification
        // response must not be ignored while an encrypted snapshot is saved.
        await this.drain(capture);detach();await this.drain(capture);this.fail(capture);await this.save(account,rotation);
        return await result(pager.complete&&!pager.stalled&&detailsComplete);
      }catch(error){
        const failure=error instanceof WorkerError?error:new WorkerError('upstream_error','拼多多官方页面结构或响应需要核对，旧记录已保留。');
        if(['auth_expired','verification_required','rate_limited'].includes(failure.kind)||!capture.validList())throw failure;
        if(inDetails)detailStop=failure.kind==='incomplete'&&Date.now()>=end?'time_budget':failure.kind==='network_error'?'network_error':'unconfirmed';
        else listStop=failure.kind==='incomplete'&&Date.now()>=end?'time_budget':'unconfirmed';
        let settled=false;
        try{await this.drain(capture);detach();await this.drain(capture);settled=true;}
        catch{detach();warnings.push('相关订单请求尚未完整结束，本轮未覆盖原有加密会话。');}
        const observed=capture.failure();
        if(observed&&['auth_expired','verification_required','rate_limited'].includes(observed.kind))throw observed;
        // A trusted list may update normal session cookies before later detail
        // work runs out of time. Persist those only after both drains succeed;
        // unknown responses/redirected login pages are not renewal evidence.
        const knownReadFailure=['incomplete','network_error'].includes(failure.kind);
        const onlyReadFailures=capture.failures.every(item=>['incomplete','network_error'].includes(item.kind));
        if(settled&&knownReadFailure&&onlyReadFailures){
          if(this.accounts.get(id)!==account||account.generation!==version||account.context!==syncContext||account.page!==syncPage||!account.verified||syncPage.isClosed?.())
            throw new WorkerError('stale_generation','此账号的浏览器会话已经更新，旧查询未覆盖当前会话。',409);
          const current=officialPage(syncPage.url());
          if(current&&new URL(current).pathname!=='/login.html'){
            try{await this.save(account,rotation);}
            catch{warnings.push('本轮会话更新未能保存，原有加密会话继续保留。');}
          }else warnings.push('当前官方页面的登录状态需要核对，本轮未覆盖原有加密会话。');
        }
        warnings.push(failure.message);return await result(false);
      }finally{
        detach();if(capture.pending.size)await bounded(Promise.allSettled([...capture.pending]),1000).catch(()=>{});
        await this.releaseAccountContext(account,syncContext);
      }
    });
  }
  async closeChallenge(id){
    const challenge=this.challenges.get(id);if(!challenge)return;
    this.challenges.delete(id);if(this.activeLogin.get(challenge.accountId)===id)this.activeLogin.delete(challenge.accountId);
    challenge.detach?.();if(!challenge.confirmed)await challenge.context.close().catch(()=>{});
  }
  async cleanup(){
    for(const [id,challenge]of this.challenges)if(this.clock()-challenge.createdAt>this.ttl)await this.closeChallenge(id);
    await this.lifecycle.cleanup();
  }
  async close(){
    for(const id of [...this.challenges.keys()])await this.closeChallenge(id);
    for(const account of this.accounts.values())await account.context?.close().catch(()=>{});
    await this.lifecycle.close();
  }
}
