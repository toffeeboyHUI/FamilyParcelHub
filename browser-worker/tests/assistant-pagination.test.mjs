import test from 'node:test';
import assert from 'node:assert/strict';
import {receivePaginationState,safeReceivePagination,paginateReceive} from '../assistant-pagination.mjs';
const row=n=>({tracking_number:'SYNTHETIC_TRACK_'+n});
const page=(offset,items,count=2,status=0)=>({kind:'list',source:'network',query_type:0,offset,count,status_type:status,data:{track_info_list:items.map(row)}});
const seed=()=>page(0,[1,2]);
const meta=[{page:'search',status:'available',groups:[{scope:'receive',has_more:true}]}];

test('native contiguous pages plus short/empty end are scoped terminal, never global completeness',()=>{
 for(const last of [[],[3]]){const entries=[seed(),page(2,last)];const r=safeReceivePagination(entries,'page_limit');assert.deepEqual(r,{pages_observed:2,rows_unique:2+last.length,terminal:true,stop_reason:'terminal'});assert.equal(Object.hasOwn(r,'complete'),false);}
 assert.equal(safeReceivePagination([seed()]).terminal,false);
});
test('a repeated identical SSR+network first page is deduplicated for the page chain',()=>{
 const a=seed(),b=structuredClone(a);b.source='ssr';b.page='search';assert.equal(receivePaginationState([a,b,page(2,[3])]).terminal,true);assert.equal(receivePaginationState([a,b]).pages_observed,1);
});
test('gaps, mixed tabs/sizes, repeated cross-page identities and data after terminal cannot prove an end',()=>{
 const cases=[[seed(),page(4,[])],[seed(),page(2,[],2,500)],[seed(),page(2,[],1)],[seed(),page(2,[1])],[seed(),page(2,[]),page(4,[])],[page(2,[])]];
 for(const entries of cases){const result=safeReceivePagination(entries);assert.equal(result.terminal,false);assert.equal(result.stop_reason,'sequence_unconfirmed');}
});
test('a conflicting same offset, unbound SSR or identity-free row cannot grant terminal proof',()=>{
 const bad=[seed(),page(0,[8,9]),page(2,[])];assert.equal(receivePaginationState(bad).sequence_confirmed,false);
 const unknown={kind:'list',source:'ssr',query_type:0,data:{track_info_list:[row(1)]}};assert.equal(receivePaginationState([unknown,seed(),page(2,[])]).terminal,false);
 const noId=page(0,[]);noId.data.track_info_list=[{shipping_id:1}];assert.equal(receivePaginationState([noId]).sequence_confirmed,false);
});
test('a failed later read revokes a terminal display claim, not earlier observations',()=>{
 const entries=[seed(),page(2,[])],before=structuredClone(entries);assert.deepEqual(safeReceivePagination(entries,'query_failed',true),{pages_observed:2,rows_unique:2,terminal:false,stop_reason:'query_failed'});assert.deepEqual(entries,before);
});
test('normal scrolling observes serial official pages; it does not issue API requests or edit stores',async()=>{
 const entries=[seed()],actions=[];let active=false,now=12000;
 const result=await paginateReceive({page:{mouse:{wheel:async(x,y)=>{assert.equal(active,false);active=true;actions.push([x,y]);entries.push(page(2,[3]));active=false;}}},entries,ssr:meta,remaining:()=>now,wait:async()=>{},drain:async()=>{},inspect:async()=>{},reserve:6500});
 assert.deepEqual(actions,[[0,1600]]);assert.deepEqual(result,{attempted:true,stop_reason:'terminal'});
});
test('scroll loops are bounded for no progress, page budget, absent support and time reserve',async()=>{
 for(const scenario of ['no_progress','page_limit','budget','unavailable']){
  let calls=0;const entries=[seed()],p={mouse:{wheel:async()=>{calls++;if(scenario==='page_limit')entries.push(page(calls*2,[10+calls*2,11+calls*2]));}}};
  const r=await paginateReceive({page:scenario==='unavailable'?{}:p,entries,ssr:meta,remaining:()=>scenario==='budget'?6900:12000,wait:async()=>{},drain:async()=>{},inspect:async()=>{},reserve:6500});
  assert.equal(r.stop_reason,scenario);assert.equal(calls,scenario==='no_progress'?2:scenario==='page_limit'?5:0);
 }
});
test('an ordinary failed page stops further scrolling while preserving a valid earlier page',async()=>{
 const entries=[seed()];let calls=0,failed=false;
 const result=await paginateReceive({page:{mouse:{wheel:async()=>{calls++;failed=true;}}},entries,ssr:meta,remaining:()=>12000,wait:async()=>{},drain:async()=>{},inspect:async()=>{},failed:()=>failed,reserve:6500});
 assert.equal(calls,1);assert.equal(result.stop_reason,'query_failed');assert.equal(entries.length,1);
});
