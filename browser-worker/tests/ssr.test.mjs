import test from 'node:test';
import assert from 'node:assert/strict';
import { readAssistantSSR,safeSSRDocuments } from '../assistant-ssr.mjs';
import { sanitizePreviewBody,PREVIEW_PAGES } from '../assistant-preview.mjs';

async function read(raw,index=0,options={}){
  const previous=globalThis.window;globalThis.window={rawData:raw};
  try{return await readAssistantSSR({url:()=>PREVIEW_PAGES[index],evaluate:async(fn,arg)=>fn(arg)},options);}
  finally{globalThis.window=previous;}
}

for(const length of [160,196,300])test('sync SSR preserves complete physical text and title at length '+length,async()=>{
  const prefix='收件人已从柜取走快件',text=prefix+'合'.repeat(length-prefix.length);
  const raw={store:{phoneList:[],noPickupPackageData:{count:1,combine_list:[{combine_track_list:[{tracking_number:'SYNTHETIC_LONG_TEXT',pick_code:'A-1',track_desc:text,package_desc:text}]}]}}};
  const value=await read(raw,1,{includeBusinessText:true});
  assert.equal(value.meta.status,'available');assert.equal(value.meta.pickup_count_matches,true);
  const p=sanitizePreviewBody('pickup',value.payloads.find(p=>p.kind==='pickup').body,{includeBusinessText:true}).combine_list[0];
  assert.equal(p.track_desc,text);assert.equal(p.package_desc,text);
  const preview=await read(raw,1);assert(!JSON.stringify(preview).includes(text));
});

for(const length of [301,600])test('overlong known physical text cannot prove a complete pickup SSR at length '+length,async()=>{
  const text='合'.repeat(length),row={tracking_number:'SYNTHETIC_LONG_TEXT',track_desc:text,package_desc:text};
  const raw={store:{phoneList:[],noPickupPackageData:{count:1,combine_list:[{combine_track_list:[row]}]}}};
  const value=await read(raw,1,{includeBusinessText:true});
  assert.equal(value.meta.status,'schema');assert.equal(value.meta.pickup_count_matches,false);
  assert.throws(()=>sanitizePreviewBody('pickup',{result:{count:1,combine_list:[row]}},{includeBusinessText:true}),e=>e.kind==='schema');
});

test('unsafe known source text is a controlled failure rather than silently discarded',()=>{
  for(const text of ['合成\u0001原文','Cookie=SYNTHETIC_PRIVATE','https://synthetic.invalid']){
    assert.throws(()=>sanitizePreviewBody('pickup',{result:{count:1,combine_list:[{tracking_number:'SYNTHETIC_TEXT',track_desc:text}]}},{includeBusinessText:true}),e=>e.kind==='schema'&&!e.message.includes('SYNTHETIC_PRIVATE'));
  }
});
function initial(){return {phoneList:Array.from({length:7},(_,n)=>({mobile_id:'SYNTHETIC_ID_'+n,mock_mobile:'199****0001',alias:'合成家人'+n,token:'NEVER_SECRET'})),expressTabs:[{status_type:0,count:10}],mailExpressTabs:[{status:'ALL',count:0}],expressListData:{'0':{list:Array.from({length:10},(_,n)=>({order_sn:'SYNTHETIC_ORDER_'+n,tracking_number:'SYNTHETIC_TRACK_'+n,pick_code:'A-'+n,headers:{token:'NEVER_SECRET'},address:'NEVER_SECRET'})),page:1,isTake:true,hasMoreExpressList:true}},noPickupPackageData:{}};}

test('search SSR yields seven masked phone rows and ten receive rows through existing sanitizer, with partial paging metadata',async()=>{
  const result=await read({store:initial(),credentials:'NEVER_SECRET'}),entries=result.payloads.map(p=>({kind:p.kind,data:sanitizePreviewBody(p.kind,p.body)}));
  assert.equal(entries.find(e=>e.kind==='phones').data.new_binding_list.length,7);assert.equal(entries.find(e=>e.kind==='list').data.track_info_list.length,10);assert.equal(entries.find(e=>e.kind==='phones').data.new_binding_list[0].phone_masked,'199****0001');
  assert.equal(result.meta.groups[0].scope,'receive');assert.equal(result.meta.groups[0].page,1);assert.equal(result.meta.groups[0].has_more,true);assert(!JSON.stringify(result).includes('NEVER_SECRET'));
  const safe=safeSSRDocuments([result.meta]);assert(!JSON.stringify(safe).includes('SYNTHETIC_ID'));assert(!JSON.stringify(safe).includes('SYNTHETIC_TRACK'));assert(!JSON.stringify(safe).includes('199'));
});
test('pickup uses the publicly proven rawData.stores.store wrapper and exact pickup fields',async()=>{
  const result=await read({stores:{store:{phoneList:[],noPickupPackageData:{count:1,combine_list:[{company_name:'SYNTHETIC_STATION',address:'SYNTHETIC_ADDRESS',contact_phone:'19900000001',combine_track_list:[{shipping_id:'SYNTHETIC_SHIP',tracking_number:'SYNTHETIC_TRACK',pick_code:'B-20',pickup_status:0}]}]}}}},1);
  assert.equal(result.meta.store_path,'rawData.stores.store');assert.equal(result.meta.parcel_rows,1);const entry=result.payloads.find(p=>p.kind==='pickup');assert.equal(sanitizePreviewBody(entry.kind,entry.body).combine_list[0].pick_code,'B-20');
});
test('SSR cannot guess receive/send from a group key or hide unknown row schemas',async()=>{
  const s=initial();s.expressListData['0'].isTake='true';const result=await read({store:s});assert.equal(result.meta.status,'schema');assert(!result.payloads.some(p=>p.kind==='list'));assert(result.meta.group_fields.some(f=>f.field==='isTake'&&f.types.includes('string')));
  const s2=initial();s2.expressListData['0'].list=[{unexpected:'NEVER_SECRET'}];const result2=await read({store:s2});const list=result2.payloads.find(p=>p.kind==='list');assert.throws(()=>sanitizePreviewBody(list.kind,list.body),e=>e.kind==='schema');assert.equal(result2.meta.unknown_parcel_key_count,1);assert(!JSON.stringify(safeSSRDocuments([result2.meta])).includes('unexpected'));
});
test('full mock-mobile values and arbitrary window/store/row secrets never leave SSR projection',async()=>{
  const s=initial();s.phoneList[0].mock_mobile='19900000001';Object.defineProperty(s,'credentials',{enumerable:true,get(){throw new Error('must not read unknown store values');}});Object.defineProperty(s.phoneList[0],'secret',{enumerable:true,get(){throw new Error('must not read unknown row values');}});
  const result=await read({store:s});assert(!JSON.stringify(result).includes('19900000001'));assert(!JSON.stringify(result).includes('NEVER_SECRET'));assert(result.meta.unknown_phone_key_count>0);
});
test('missing store is absent rather than empty parcel success and oversized SSR is explicitly limited',async()=>{
  assert.deepEqual((await read({stores:{}})).payloads,[]);assert.equal((await read({stores:{}})).meta.status,'absent');
  const s=initial();s.expressListData['0'].list=Array(301).fill({order_sn:'SYNTHETIC_ORDER'});const large=await read({store:s});assert.equal(large.meta.status,'limit');assert(!large.payloads.some(p=>p.kind==='list'));
});

test('pickup station grouping flattens all inner packages, counts native values without changing their status',async()=>{
  const groups=[{company_name:'SYNTHETIC_SITE',address:'SYNTHETIC_ADDRESS',contact_phone:'19900000001',combine_track_list:[{tracking_number:'SYNTHETIC_A',pick_code:'C-1',pickup_status:0},{tracking_number:'SYNTHETIC_B',pick_code:'C-2',pickup_status:2}]},{combine_track_list:[{tracking_number:'SYNTHETIC_C',order_list:[{order_sn:'SYNTHETIC_ORDER'}]}]}];
  const result=await read({stores:{store:{noPickupPackageData:{count:4,combine_list:groups}}}},1);
  assert.equal(result.meta.status,'available');assert.equal(result.meta.pickup_group_rows,2);assert.equal(result.meta.parcel_rows,3);assert.equal(result.meta.pickup_server_count,4);assert.equal(result.meta.pickup_count_matches,false);assert.equal(result.meta.pickup_code_rows,2);
  const e=result.payloads.find(p=>p.kind==='pickup'),data=sanitizePreviewBody(e.kind,e.body);assert.equal(data.count,4);assert.equal(data.combine_list.length,3);assert.deepEqual(data.combine_list.slice(0,2).map(r=>r.pickup_status),[0,2]);
  const text=JSON.stringify(result);for(const x of ['SYNTHETIC_SITE','SYNTHETIC_ADDRESS','19900000001'])assert(!text.includes(x));
  assert(result.meta.pickup_group_fields.some(r=>r.field==='combine_track_list'&&r.types.includes('array')));
});
test('pickup unknown or excessive grouping is explicit failure rather than successful empty data',async()=>{
  for(const data of [{count:1,combine_list:[{unknown:'NEVER_SECRET'}]},{count:301,combine_list:[{combine_track_list:Array(301).fill({tracking_number:'SYNTHETIC_TRACK'})}]},{count:0,combine_list:Array(33).fill({combine_track_list:[]})}]){
    const result=await read({store:{noPickupPackageData:data}},1);assert(['schema','limit'].includes(result.meta.status));assert.equal(result.payloads.length,0);assert(!JSON.stringify(result).includes('NEVER_SECRET'));
  }
  const result=await read({store:{noPickupPackageData:{count:0,combine_list:[]}}},1);assert.equal(result.meta.pickup_count_matches,true);assert.equal(result.payloads[0].body.result.count,0);
});
test('station depth does not consume packet depth, and nested packet overflow remains rejected',async()=>{
  const result=await read({store:{noPickupPackageData:{count:1,combine_list:[{combine_track_list:[{tracking_number:'SYNTHETIC_TRACK',combine_list:[{tracking_number:'SYNTHETIC_CHILD',combine_list:[{tracking_number:'SYNTHETIC_TOO_DEEP'}]}]}]}]}}},1);assert.equal(result.meta.status,'limit');
});

test('same official pickup network sanitizer accepts proven station groups without copying station/contact values',()=>{
  const data=sanitizePreviewBody('pickup',{result:{count:9,combine_list:[{company_name:'NEVER_SITE',address:'NEVER_ADDRESS',contact_phone:'19900000001',combine_track_list:[{tracking_number:'SYNTHETIC_TRACK',pick_code:'E-1',pickup_status:'0',order_list:[{order_sn:'SYNTHETIC_ORDER'}]}]}]}});
  assert.equal(data.count,9);assert.equal(data.combine_list.length,1);assert.equal(data.combine_list[0].pickup_status,'0');assert(!JSON.stringify(data).includes('NEVER_'));assert(!JSON.stringify(data).includes('19900000001'));
  assert.throws(()=>sanitizePreviewBody('pickup',{result:{count:1,combine_list:[{combine_track_list:[]},{tracking_number:'SYNTHETIC_TRACK'}]}}),e=>e.kind==='schema');
});

test('production SSR projection carries bounded station/source text privately while preview retains v4 whitelist',async()=>{
  const raw={stores:{store:{phoneList:[],noPickupPackageData:{count:1,combine_list:[{company_name:'SYNTHETIC_SITE',address:'SYNTHETIC_ADDRESS',contact_phone:'19900000001',combine_track_list:[{tracking_number:'SYNTHETIC_TRACK',track_desc:'SYNTHETIC_STATUS',package_desc:'SYNTHETIC_GOODS'}]}]}}}};
  const preview=await read(raw,1),production=await read(raw,1,{includePrivateStation:true,includeBusinessText:true});
  assert(!JSON.stringify(preview).includes('SYNTHETIC_SITE'));assert(!JSON.stringify(preview).includes('SYNTHETIC_STATUS'));
  const packet=sanitizePreviewBody('pickup',production.payloads[1].body,{includePrivateStation:true,includeBusinessText:true}).combine_list[0];assert.deepEqual(packet.station,{company_name:'SYNTHETIC_SITE',address:'SYNTHETIC_ADDRESS'});assert.equal(packet.track_desc,'SYNTHETIC_STATUS');assert.equal(packet.package_desc,'SYNTHETIC_GOODS');assert(!JSON.stringify(packet).includes('19900000001'));
  assert(!JSON.stringify(safeSSRDocuments([production.meta])).includes('SYNTHETIC_'));
});
test('production SSR known error envelopes cannot become authenticated renewal evidence',async()=>{
  for(const [code,expected] of [[43058,'auth_expired'],[54001,'verification_required'],[99999,'schema']]){
    const result=await read({error_code:code,store:initial()},0,{includeBusinessText:true});assert.equal(result.failure_kind,expected);
  }
});

test('only an explicit native first-page size and matching hasMore can seed receive offset metadata',async()=>{
 for(const size of [undefined,'10',0,101,10]){
  const store=initial();if(size!==undefined)store.expressListSize=size;const result=await read({store},0,{includeBusinessText:true});const e=result.payloads.find(e=>e.kind==='list');
  if(size===10)assert.deepEqual([e.offset,e.count,e.status_type],[0,10,0]);else for(const key of ['offset','count','status_type'])assert.equal(Object.hasOwn(e,key),false);
 }
 const store=initial();store.expressListSize=10;store.expressListData['0'].page=2;assert.equal(Object.hasOwn((await read({store},0,{includeBusinessText:true})).payloads.find(e=>e.kind==='list'),'offset'),false);
 const store2=initial();store2.expressListSize=10;store2.expressListData['0'].hasMoreExpressList=false;assert.equal(Object.hasOwn((await read({store:store2},0,{includeBusinessText:true})).payloads.find(e=>e.kind==='list'),'offset'),false);
});

for(const values of [['https://img.pddpic.com/synthetic-thumb.jpg'],['https://evil.example/synthetic.jpg'],['https://img.pddpic.com/synthetic-one.jpg','https://img.pddpic.com/synthetic-two.jpg']])test('only a single unambiguous public product image is projected '+values.length+values[0],async()=>{
 const raw={store:{noPickupPackageData:{count:1,combine_list:[{combine_track_list:[{tracking_number:'SYNTHETIC_IMAGE_TRACK',pick_code:'1-1-20',order_list:values.map(thumb_url=>({thumb_url}))}]}]}}};
 const sync=await read(raw,1,{includeBusinessText:true});const row=sync.payloads.find(x=>x.kind==='pickup').body.result.combine_list[0];
 assert.equal(row.thumbnail_url,values.length===1&&values[0].includes('img.pddpic.com')?values[0]:undefined);
 assert.equal(sanitizePreviewBody('pickup',sync.payloads[0].body,{includeBusinessText:true}).combine_list[0].thumbnail_url,row.thumbnail_url);
 const preview=await read(raw,1);assert(!JSON.stringify(preview.payloads).includes('https:'));
});
