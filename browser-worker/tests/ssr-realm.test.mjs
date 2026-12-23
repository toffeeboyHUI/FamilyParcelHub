import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readAssistantSSR as candidate } from '../assistant-ssr.mjs';

// Synthetic data only. A browser evaluate() serializes functions and does not
// retain the Node closure; calling fn(arg) in the old fixture hid this defect.
const search='https://mobile.yangkeduo.com/psnl_goods_help.html?_t_module_name=assistant_search&refer_scene=express_box';
const pickup='https://mobile.yangkeduo.com/psnl_goods_help.html?_t_module_name=assistant_pickup&refer_scene=assistant_search';
function page(url,rawData){return {url:()=>url,evaluate:async(fn,input)=>vm.runInNewContext('('+fn.toString()+')(__input)',{window:{rawData:structuredClone(rawData)},__input:structuredClone(input)},{timeout:1000})};}
function store(){return {phoneList:[{mobile_id:'SYNTHETIC_BINDING',mock_mobile:'199****0011',alias:'合成家人'}],expressTabs:[],mailExpressTabs:[],expressListSize:1,expressListData:{'0':{list:[{tracking_number:'SYNTHETIC_RECEIVE',pick_code:'1-2-3',track_desc:'合成物流原文'}],page:1,isTake:true,hasMoreExpressList:true}}};}
test('serialized sync receives its explicit text flag and preserves trusted first-page metadata',async()=>{
  const result=await candidate(page(search,{stores:{store:store()}}),{includeBusinessText:true,includePrivateStation:true});
  assert.equal(result.meta.status,'available');assert.equal(result.meta.store_path,'rawData.stores.store');assert.equal(result.meta.phone_rows,1);
  const row=result.payloads.find(x=>x.kind==='list');assert.equal(row.query_type,0);assert.equal(row.offset,0);assert.equal(row.count,1);assert.equal(row.status_type,0);assert.equal(row.body.result.track_info_list[0].track_desc,'合成物流原文');
});
test('serialized preview remains bounded and cannot claim production paging metadata or private text',async()=>{
  const result=await candidate(page(search,{store:store()}));const row=result.payloads.find(x=>x.kind==='list');
  assert.equal(result.meta.status,'available');assert.equal(row.query_type,0);assert.equal(row.offset,undefined);assert.equal(row.count,undefined);assert.equal(row.status_type,undefined);assert.equal(row.body.result.track_info_list[0].track_desc,undefined);
});
test('serialized send and unbound group conditions remain unchanged',async()=>{
  for(const mode of ['send','other_tab','missing_size','later_page','has_more_mismatch']){
    const data=store(),g=data.expressListData['0'];if(mode==='send')g.isTake=false;if(mode==='other_tab'){delete data.expressListData['0'];data.expressListData.ALL=g;}if(mode==='missing_size')delete data.expressListSize;if(mode==='later_page')g.page=2;if(mode==='has_more_mismatch')g.hasMoreExpressList=false;
    const result=await candidate(page(search,{store:data}),{includeBusinessText:true});const row=result.payloads.find(x=>x.kind==='list');assert.equal(row.offset,undefined);assert.equal(row.count,undefined);assert.equal(row.query_type,mode==='send'?1:0);
  }
});
test('serialized pickup still preserves code/station/count and excludes arbitrary source fields',async()=>{
  const data={phoneList:[],noPickupPackageData:{count:1,combine_list:[{company_name:'合成驿站',address:'合成地点',contact_phone:'SYNTHETIC_PRIVATE',combine_track_list:[{tracking_number:'SYNTHETIC_PICKUP',pick_code:'9-8-7',track_desc:'合成取件信息',cookie:'SYNTHETIC_PRIVATE'}]}]}};
  for(const includeBusinessText of [false,true]){
    const result=await candidate(page(pickup,{stores:{store:data}}),{includeBusinessText,includePrivateStation:includeBusinessText});const rows=result.payloads.find(x=>x.kind==='pickup').body.result;
    assert.equal(rows.count,1);assert.equal(rows.combine_list[0].pick_code,'9-8-7');assert.equal(result.meta.pickup_count_matches,true);assert.equal(rows.combine_list[0].track_desc,includeBusinessText?'合成取件信息':undefined);assert.equal(rows.combine_list[0].station?.company_name,includeBusinessText?'合成驿站':undefined);assert(!JSON.stringify(result).includes('SYNTHETIC_PRIVATE'));
  }
});
test('serialized missing/error stores never become successful empty inventory',async()=>{
  const absent=await candidate(page(search,{}),{includeBusinessText:true});assert.equal(absent.meta.status,'absent');assert.equal(absent.payloads.length,0);
  const auth=await candidate(page(search,{code:43058,store:store()}),{includeBusinessText:true});assert.equal(auth.failure_kind,'auth_expired');
  const schema=store();schema.expressListData['0'].isTake='not-confirmed';const result=await candidate(page(search,{store:schema}),{includeBusinessText:true});assert.equal(result.meta.status,'schema');
});
