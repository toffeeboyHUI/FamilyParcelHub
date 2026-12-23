import { serial } from './browser.mjs';
import { generation, OFFICIAL_ORIGIN, WorkerError } from './core.mjs';
import { inspectPreviewPage } from './assistant-preview.mjs';

const waybill = /^[A-Z0-9][A-Z0-9_-]{5,63}$/;
const carrierRef = /^[0-9]{1,16}$/;
const fail = (kind, message, status=502) => new WorkerError(kind,message,status);

export function validateWaybillRequest(track, carrier) {
  if (typeof track !== 'string' || !waybill.test(track) || typeof carrier !== 'string' || carrier && !carrierRef.test(carrier))
    throw fail('invalid_input','拼多多运单查询参数无效。',400);
}

export function matchedCarrier(entries, track) {
  const ids = new Set();
  for(const entry of entries){
    const rows=entry.kind==='pickup'?entry.data.combine_list:entry.kind==='list'?entry.data.track_info_list||[]:[];
    for(const row of rows){
      if(row.tracking_number!==track)continue;
      const value=String(row.shipping_id??'');
      if(carrierRef.test(value))ids.add(value);
    }
  }
  if(ids.size!==1)throw fail('schema','当前收件清单未能确认这件包裹的承运信息，已保留已有记录。');
  return [...ids][0];
}

export function parseWaybillShipping(shipping, track, carrier) {
  if(shipping?.trackingNumber!==track || String(shipping?.shippingId??'')!==carrier)
    throw fail('schema','拼多多详情没有返回与当前运单一致的信息。');
  const remark=typeof shipping.packageInfo==='string'?shipping.packageInfo.trim():'';
  const name=remark.match(/^(?:["“「])?([\p{L}\p{M}\p{N}·_. -]{1,25})(?:["”」])?\s*收到的包裹[。.]?$/u)?.[1]?.trim()||'';
  const alias=/[0-9]{7}/.test(name)?'':name;
  const rows=shipping.traces;
  if(!Array.isArray(rows)||rows.length>160)throw fail('schema','拼多多物流轨迹的格式暂时无法确认。');
  const events=rows.flatMap(row=>{
    if(typeof row?.time!=='string'||!/^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?$/.test(row.time.trim()))return [];
    if(typeof row.info!=='string'||row.info.length>1800||/https?:\/\/|(?:cookie|authorization|access[_-]?token)\s*[:=]/i.test(row.info))return [];
    const text=row.info.replace(/[\u0000-\u001f\u007f]/g,' ').replace(/1[3-9]\d{9}/g,number=>number.slice(0,3)+'****'+number.slice(-4)).trim();
    return text?[{time:row.time.trim(),text}]:[];
  });
  if(!events.length&&!alias)throw fail('schema','拼多多暂未提供可显示的轨迹或亲友备注。');
  return {tracking_number:track,carrier_ref:carrier,alias,events};
}

export async function readAssistantWaybill(manager,id,version,track,carrier) {
  generation(version);validateWaybillRequest(track,carrier);
  const account=await manager.account(id);
  return serial(account,async()=>{
    const current=async()=>{
      if(manager.activeLogin.has(id))throw fail('busy','账号正在授权，请稍后再查。',409);
      const saved=await manager.profiles.load(id);
      if(!saved||saved.generation!==version||saved.account_id!==id)
        throw fail('state_error','当前账号的授权版本暂时无法读取。',409);
      return saved;
    };
    await current();
    if(!carrier){
      const list=await manager.readLocked(account,id,version,{mode:'preview'});
      carrier=matchedCarrier(list.entries,track);
    }
    const saved=await current();
    const url=new URL('/psnl_goods_help.html',OFFICIAL_ORIGIN);
    url.search=new URLSearchParams({_t_module_name:'assistant_waybill',shipping_id:carrier,tracking_number:track,refer_scene:'search'}).toString();
    const {context,page}=await manager.newContext(saved,{serviceWorkers:'block'});
    try{
      let blockedKind='';
      await context.route('**/*',async route=>{
        const request=route.request();
        if(request.method()!=='GET'||request.resourceType()!=='document'||request.url()!==url.href)return route.abort();
        let original;
        try{original=await route.fetch({maxRedirects:0,timeout:13000});}
        catch{return route.abort();}
        if(original.status()>=300&&original.status()<400){
          let target;
          try{target=new URL(original.headers().location,url);}catch{}
          if(target?.origin===OFFICIAL_ORIGIN&&/login|verification/.test(target.pathname))
            blockedKind=/verification/.test(target.pathname)?'verification_required':'auth_expired';
          return route.abort();
        }
        return route.fulfill({response:original});
      });
      const response=await page.goto(url.href,{waitUntil:'domcontentloaded',timeout:14000}).catch(()=>{
        if(blockedKind)throw fail(blockedKind,'拼多多详情需要本人确认授权。',409);
        throw fail('upstream_error','拼多多的官方详情暂时无法读取。');
      });
      if(response?.status()===429)throw fail('rate_limited','拼多多暂时限制查询频率。',429);
      if(response?.status()===401)throw fail('auth_expired','拼多多详情需要重新登录。',401);
      if(response?.status()===403)throw fail('verification_required','拼多多详情需要官方验证。',409);
      if(response?.status()!==200||page.url()!==url.href)
        throw fail('upstream_error','拼多多的官方详情暂时无法读取。');
      await inspectPreviewPage(page,{fullBody:true});
      // Pick only user-visible business fields. Never export raw SSR data,
      // maps, advertisement links, contact numbers or authorization state.
      const observed=await page.evaluate(()=>{
        const raw=window.rawData,store=raw?.stores?.store??raw?.store;
        const value=store?.traceData?.shipping;
        if(!value)return null;
        const str=(value,max)=>typeof value==='string'&&value.length<=max?value:null;
        return {trackingNumber:str(value.trackingNumber,64),shippingId:typeof value.shippingId==='number'?value.shippingId:str(value.shippingId,16),
          packageInfo:str(value.packageInfo,120),traces:Array.isArray(value.traces)&&value.traces.length<=160?
            value.traces.map(row=>({time:str(row?.time,32),info:str(row?.info,1800)})):null};
      });
      const result=parseWaybillShipping(observed,track,carrier);
      await current();
      return result;
    }finally{await context.close();}
  });
}

