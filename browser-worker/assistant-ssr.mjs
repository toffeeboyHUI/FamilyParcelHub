import { WorkerError,OFFICIAL_ORIGIN } from './core.mjs';

export const PHONE_FIELDS=Object.freeze(['mobile_id','mock_mobile','alias','mobile_type','is_main','is_self']);
export const PARCEL_FIELDS=Object.freeze(['order_sn','shipping_id','tracking_number','shipping_name','status_type','status_type_desc','source_type','source_type_desc','mail_status','status','pick_code','send_code','pickup_status','count','order_list','combine_list']);
export const PICKUP_GROUP_FIELDS=Object.freeze(['company_name','address','contact_phone','combine_track_list']);
export const GROUP_FIELDS=Object.freeze(['list','page','isTake','hasMoreExpressList']);
export const PRODUCTION_PARCEL_FIELDS=Object.freeze([...PARCEL_FIELDS,'track_desc','package_desc']);
const TYPES=new Set(['string','number','boolean','array','object','null','missing','other']);
const plain=x=>x!==null&&typeof x==='object'&&!Array.isArray(x);
const count=x=>Number.isSafeInteger(x)&&x>=0?Math.min(x,10000):0;
function fieldShape(value,allowed){
  const out=[];
  for(const item of Array.isArray(value)?value:[]){
    if(!item||!allowed.includes(item.field)||!Array.isArray(item.types))continue;
    out.push({field:item.field,types:[...new Set(item.types.filter(t=>TYPES.has(t)))].sort(),present:count(item.present)});
  }
  return out.slice(0,allowed.length);
}
export function safeSSRDocuments(value){
  return (Array.isArray(value)?value:[]).slice(0,2).map(x=>({page:x?.page==='pickup'?'pickup':'search',store_path:['rawData.store','rawData.stores.store'].includes(x?.store_path)?x.store_path:'absent',status:['available','absent','schema','limit'].includes(x?.status)?x.status:'absent',
    phone_rows:count(x?.phone_rows),parcel_rows:count(x?.parcel_rows),unknown_phone_key_count:count(x?.unknown_phone_key_count),unknown_parcel_key_count:count(x?.unknown_parcel_key_count),
    pickup_group_rows:count(x?.pickup_group_rows),pickup_server_count:Number.isSafeInteger(x?.pickup_server_count)&&x.pickup_server_count>=0?x.pickup_server_count:null,pickup_count_matches:typeof x?.pickup_count_matches==='boolean'?x.pickup_count_matches:null,pickup_code_rows:count(x?.pickup_code_rows),pickup_group_fields:fieldShape(x?.pickup_group_fields,PICKUP_GROUP_FIELDS),
    ...(x?.product_metadata?{product_metadata:{title_rows:count(x.product_metadata.title_rows),image_rows:count(x.product_metadata.image_rows),projected_image_rows:count(x.product_metadata.projected_image_rows),image_keys:(Array.isArray(x.product_metadata.image_keys)?x.product_metadata.image_keys:[]).filter(k=>['thumburl','imageurl','picurl','goodsimageurl','goodsimgurl','goodsthumburl','goodspic','goodsimg'].includes(k)).slice(0,8),cdn_rows:count(x.product_metadata.cdn_rows)}}:{}),
    phone_fields:fieldShape(x?.phone_fields,PHONE_FIELDS),parcel_fields:fieldShape(x?.parcel_fields,PRODUCTION_PARCEL_FIELDS),group_fields:fieldShape(x?.group_fields,GROUP_FIELDS),
    groups:(Array.isArray(x?.groups)?x.groups:[]).slice(0,32).map(g=>({scope:g?.scope==='send'?'send':g?.scope==='receive'?'receive':'unknown',tab_key_kind:['numeric','all','other'].includes(g?.tab_key_kind)?g.tab_key_kind:'other',page:count(g?.page),row_count:count(g?.row_count),has_more:typeof g?.has_more==='boolean'?g.has_more:null}))}));
}
export async function readAssistantSSR(page,{includePrivateStation=false,includeBusinessText=false}={}){
  const url=new URL(page.url()),name=url.searchParams.get('_t_module_name');
  if(url.origin!==OFFICIAL_ORIGIN||url.pathname!=='/psnl_goods_help.html'||!['assistant_search','assistant_pickup'].includes(name))throw new WorkerError('schema','SSR页面不在已确认官方入口范围。');
  const result=await page.evaluate(({isPickup,phoneFields,parcelFields,groupFields,pickupGroupFields,includePrivateStation,includeBusinessText,inspectBusinessFailure})=>{
    // PREVIEW_SSR_BUSINESS_V4. Only proven business properties cross process;
    // Cookie/storage/headers, unknown keys and arbitrary rawData never do.
    const kind=x=>x===undefined?'missing':x===null?'null':Array.isArray(x)?'array':typeof x==='object'?'object':['string','number','boolean'].includes(typeof x)?typeof x:'other';
    const object=x=>x&&typeof x==='object'&&!Array.isArray(x);
    const shape=(rows,keys)=>keys.filter(k=>rows.some(r=>object(r)&&Object.hasOwn(r,k))).map(field=>({field,types:[...new Set(rows.filter(object).filter(r=>Object.hasOwn(r,field)).map(r=>kind(r[field])))],present:rows.filter(r=>object(r)&&Object.hasOwn(r,field)).length}));
    const unknown=(rows,keys)=>rows.filter(object).reduce((n,r)=>n+Object.keys(r).filter(k=>!keys.includes(k)).length,0);
    let projectionSchema=false;
    const scalar=(x,max=160)=>['string','number','boolean'].includes(typeof x)&&!(typeof x==='string'&&x.length>max)?x:undefined;
    const select=(row,keys)=>{if(!object(row))return null;const out={};for(const k of keys){const business=k==='track_desc'||k==='package_desc',v=scalar(row[k],business?300:160);if(business&&row[k]!=null&&(typeof row[k]!=='string'||typeof v!=='string'))projectionSchema=true;if(v!==undefined)out[k]=v;}return out;};
    let projectionLimit=false;
    const packet=(row,depth=0)=>{
      const out=select(row,parcelFields);if(!out)return null;
      if(Array.isArray(row.order_list)&&row.order_list.length>300||Array.isArray(row.combine_list)&&(row.combine_list.length>300||depth>=1))projectionLimit=true;
      if(Array.isArray(row.order_list)&&row.order_list.length<=300)out.order_list=row.order_list.map(r=>select(r,['order_sn']));
      if(depth<1&&Array.isArray(row.combine_list)&&row.combine_list.length<=300)out.combine_list=row.combine_list.map(r=>packet(r,depth+1));
      return out;
    };
    const raw=window.rawData;
    // Older assistant_search framework: rawData.store. Newer pdd_all
    // createStores/fromJS decoder: rawData.stores["store"]. Both public.
    const path=object(raw?.store)?'rawData.store':object(raw?.stores?.store)?'rawData.stores.store':'absent';
    const store=path==='rawData.store'?raw.store:path==='rawData.stores.store'?raw.stores.store:null;
    let failure_kind=null;
    if(inspectBusinessFailure){
      const envelopes=[raw,raw?.result,raw?.data,store].filter(object),codes=envelopes.flatMap(v=>[v.error_code,v.errorCode,v.code]).filter(v=>v!==undefined&&v!==null).map(String);
      if(codes.some(c=>['40001','43058'].includes(c)))failure_kind='auth_expired';
      else if(codes.some(c=>['40017','45054','54001','54002','54003','54016','54017'].includes(c)))failure_kind='verification_required';
      else if(codes.some(c=>!['0','200'].includes(c))||envelopes.some(v=>['success','ok'].some(k=>Object.hasOwn(v,k)&&v[k]!==true)||['error','error_msg','errorMsg'].some(k=>Object.hasOwn(v,k)&&Boolean(v[k]))))failure_kind='schema';
    }
    const meta={page:isPickup?'pickup':'search',store_path:path,status:store?'available':'absent',phone_rows:0,parcel_rows:0,unknown_phone_key_count:0,unknown_parcel_key_count:0,phone_fields:[],parcel_fields:[],group_fields:[],groups:[],pickup_group_rows:0,pickup_server_count:null,pickup_count_matches:null,pickup_code_rows:0,pickup_group_fields:[]};
    if(!store)return {meta,payloads:[],failure_kind};
    const payloads=[],phones=store.phoneList;
    if(Array.isArray(phones)){
      meta.phone_rows=phones.length;meta.phone_fields=shape(phones.slice(0,300),phoneFields);meta.unknown_phone_key_count=unknown(phones.slice(0,300),phoneFields);
      if(phones.length>300)meta.status='limit';
      else payloads.push({kind:'phones',body:{new_binding_list:phones.map(row=>{
        const out=select(row,['mobile_id','alias','mobile_type','is_main','is_self']);
        if(out&&typeof row.mock_mobile==='string'&&/^\d{0,3}\*{3,8}\d{0,4}$/.test(row.mock_mobile))out.mask_mobile=row.mock_mobile;
        return out;
      })}});
    }
    if(!isPickup){
      if(Array.isArray(store.expressTabs)&&Array.isArray(store.mailExpressTabs)){
        if(store.expressTabs.length>300||store.mailExpressTabs.length>300)meta.status='limit';
        else payloads.push({kind:'tabs',body:{result:{status_tab_list:store.expressTabs.map(row=>select(row,['status_type','count','name','status_type_desc'])),mail_tab_list:store.mailExpressTabs.map(row=>select(row,['status','count','name']))}}});
      }
      const groups=object(store.expressListData)?Object.entries(store.expressListData):[];
      if(groups.length>32)meta.status='limit';
      const groupValues=groups.slice(0,32).map(([,g])=>g);meta.group_fields=shape(groupValues,groupFields);
      const allRows=[];
      for(const [tab,g] of groups.slice(0,32)){
        if(!object(g)||!Array.isArray(g.list)||typeof g.isTake!=='boolean'){meta.status='schema';continue;}
        meta.groups.push({scope:g.isTake?'receive':'send',tab_key_kind:/^\d{1,3}$/.test(tab)?'numeric':tab==='ALL'?'all':'other',page:Number.isSafeInteger(g.page)?g.page:0,row_count:g.list.length,has_more:typeof g.hasMoreExpressList==='boolean'?g.hasMoreExpressList:null});
        meta.parcel_rows+=g.list.length;
        if(meta.parcel_rows>300){meta.status='limit';continue;}
        allRows.push(...g.list);
        const paging={};
        // Only first-page metadata explicitly present in the official store may
        // seed a network offset chain. Do not guess its list size or tab id.
        if(includeBusinessText&&g.isTake&&/^\d{1,3}$/.test(tab)&&g.page===1&&Number.isSafeInteger(store.expressListSize)&&store.expressListSize>=1&&store.expressListSize<=100&&g.list.length<=store.expressListSize&&g.hasMoreExpressList===(g.list.length===store.expressListSize))Object.assign(paging,{status_type:Number(tab),offset:0,count:store.expressListSize});
        payloads.push({kind:'list',query_type:g.isTake?0:1,...paging,body:{result:{[g.isTake?'track_info_list':'mail_order_list']:g.list.map(row=>packet(row))}}});
      }
      meta.parcel_fields=shape(allRows,parcelFields);meta.unknown_parcel_key_count=unknown(allRows,parcelFields);
    }else{
      const p=store.noPickupPackageData;
      if(object(p)&&Number.isSafeInteger(p.count)&&p.count>=0&&Array.isArray(p.combine_list)){
        // Official combine_list contains STATION groups; combine_track_list
        // contains parcel rows. Group depth is not a parcel-combination depth.
        // Only field names/type/counts of station information leave the page.
        meta.pickup_group_rows=p.combine_list.length;meta.pickup_server_count=p.count;
        const groups=p.combine_list.slice(0,32),allRows=[],projectedRows=[];
        const station=group=>{const out={};for(const key of ['company_name','address']){const v=group[key];if(typeof v==='string'&&v.length<=300&&!/[\u0000-\u001f\u007f]|https?:\/\//i.test(v))out[key]=v;}return out;};
        meta.pickup_group_fields=shape(groups,pickupGroupFields);
        if(p.combine_list.length>32)meta.status='limit';
        for(const group of groups){
          if(!object(group)||!Array.isArray(group.combine_track_list)){meta.status='schema';continue;}
          meta.parcel_rows+=group.combine_track_list.length;
          if(meta.parcel_rows>300){meta.status='limit';continue;}
          allRows.push(...group.combine_track_list);
          for(const row of group.combine_track_list){const out=packet(row);if(out&&includeBusinessText){const nested=[row,...(Array.isArray(row.order_list)?row.order_list.slice(0,20):[]),...(Array.isArray(row.goods_list)?row.goods_list.slice(0,20):[])].filter(object);const pictures=new Set();for(const item of nested)for(const [key,value]of Object.entries(item).slice(0,80)){if(!['thumburl','imageurl','picurl','goodsimageurl','goodsimgurl','goodsthumburl','goodspic','goodsimg'].includes(key.replaceAll('_','').toLowerCase())||typeof value!=='string')continue;try{const u=new URL(value.startsWith('//')?'https:'+value:value);if(['http:','https:'].includes(u.protocol)&&!u.username&&!u.password&&!u.port&&!u.hash&&value.length<=2048&&['img.pddpic.com','commimg.pddpic.com','funimg.pddpic.com','images.pinduoduo.com'].includes(u.hostname)&&!/[\u0000-\u0020\u007f\\]/.test(value)&&!/(?:token|cookie|authorization|session)=/i.test(u.search)){u.protocol='https:';pictures.add(u.href);}}catch{}}if(pictures.size===1)out.thumbnail_url=[...pictures][0];}if(out&&includePrivateStation){const site=station(group);if(Object.keys(site).length)out.station=site;}projectedRows.push(out);}
        }
        meta.parcel_fields=shape(allRows,parcelFields);meta.unknown_parcel_key_count=unknown(allRows,parcelFields);
        // Business-row shape only: no product URLs, unknown values, or session
        // state leave the page during this feasibility audit.
        const names=new Set(['goodsname','goodstitle']),images=new Set(['thumburl','imageurl','picurl','goodsimageurl','goodsimgurl','goodsthumburl','goodspic','goodsimg']);
        let titleRows=0,imageRows=0,cdnRows=0;const imageKeys=new Set();
        for(const row of allRows){
          const nested=[row,...(Array.isArray(row?.order_list)?row.order_list.slice(0,20):[]),...(Array.isArray(row?.goods_list)?row.goods_list.slice(0,20):[])].filter(object);
          const has=(keys)=>nested.some(r=>Object.entries(r).slice(0,80).some(([k,v])=>keys.has(k.replaceAll('_','').toLowerCase())&&typeof v==='string'&&v.trim().length>0));
          if(has(names))titleRows++;if(has(images))imageRows++;
          let knownCdn=false;for(const item of nested)for(const [key,value]of Object.entries(item).slice(0,80)){const k=key.replaceAll('_','').toLowerCase();if(images.has(k)&&typeof value==='string'&&value.trim()){imageKeys.add(k);try{const u=new URL(value.startsWith('//')?'https:'+value:value);if(['img.pddpic.com','commimg.pddpic.com','funimg.pddpic.com','images.pinduoduo.com'].includes(u.hostname))knownCdn=true;}catch{}}}if(knownCdn)cdnRows++;
        }
        meta.product_metadata={title_rows:titleRows,image_rows:imageRows,projected_image_rows:projectedRows.filter(r=>r?.thumbnail_url).length,image_keys:[...imageKeys].sort(),cdn_rows:cdnRows};
        meta.pickup_code_rows=allRows.filter(row=>typeof row?.pick_code==='string'&&row.pick_code.trim()!=='').length;
        meta.pickup_count_matches=meta.status==='available'?p.count===meta.parcel_rows:null;
        if(meta.status==='available')payloads.push({kind:'pickup',body:{result:{count:p.count,combine_list:projectedRows}}});
      }
    }
    if(projectionLimit)meta.status='limit';if(projectionSchema){meta.status='schema';if(isPickup)meta.pickup_count_matches=false;}return {meta,payloads,failure_kind};
  },{isPickup:name==='assistant_pickup',phoneFields:PHONE_FIELDS,parcelFields:includeBusinessText?PRODUCTION_PARCEL_FIELDS:PARCEL_FIELDS,groupFields:GROUP_FIELDS,pickupGroupFields:PICKUP_GROUP_FIELDS,includePrivateStation,includeBusinessText,inspectBusinessFailure:includeBusinessText});
  if(!plain(result)||!plain(result.meta)||!Array.isArray(result.payloads))throw new WorkerError('schema','SSR只读业务投影结构无法确认。');
  return result;
}
