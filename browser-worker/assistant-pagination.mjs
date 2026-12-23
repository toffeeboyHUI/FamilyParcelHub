// Read-only native assistant pagination. No fetch, token construction or store writes.
// Protocol source: official assistant_search getExpressList + expressListRequestModel.
const integer=(n,max=3000)=>Number.isSafeInteger(n)&&n>=0&&n<=max;
const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
const rows=e=>e?.kind==='list'&&e.query_type===0&&Array.isArray(e.data?.track_info_list)?e.data.track_info_list:null;
function key(row){
  for(const name of ['tracking_number','order_sn'])if(typeof row?.[name]==='string'&&row[name].trim())return name+':'+row[name].trim();
  return null;
}
export function receivePaginationState(entries){
  const observations=(Array.isArray(entries)?entries:[]).filter(e=>rows(e)!==null);
  const unique=new Set();for(const e of observations)for(const row of rows(e)){const id=key(row);if(id)unique.add(id);}
  const pages=observations.filter(e=>integer(e.offset)&&integer(e.count,100)&&e.count>0&&integer(e.status_type,1000)&&rows(e).length<=e.count);
  const seed=pages.find(e=>e.offset===0),base={pages_observed:new Set(pages.map(e=>e.status_type+':'+e.count+':'+e.offset)).size,rows_unique:unique.size,terminal:false,sequence_confirmed:false};
  if(!seed)return {...base,stop_reason:observations.length?'sequence_unconfirmed':'not_observed'};
  if(pages.length!==observations.length)return {...base,stop_reason:'sequence_unconfirmed'};
  if(pages.some(e=>e.status_type!==seed.status_type||e.count!==seed.count))return {...base,stop_reason:'sequence_unconfirmed'};
  const byOffset=new Map();for(const e of pages){const previous=byOffset.get(e.offset);if(previous&&!same(rows(previous),rows(e)))return {...base,stop_reason:'sequence_unconfirmed'};byOffset.set(e.offset,e);}
  let expected=0,terminal=false;const seen=new Set();
  for(const [offset,e] of [...byOffset.entries()].sort((a,b)=>a[0]-b[0])){
    if(offset!==expected||terminal)return {...base,stop_reason:'sequence_unconfirmed'};
    for(const row of rows(e)){const id=key(row);if(!id||seen.has(id))return {...base,stop_reason:'sequence_unconfirmed'};seen.add(id);}
    terminal=rows(e).length<e.count;expected+=e.count;
  }
  return {...base,terminal,sequence_confirmed:true,stop_reason:terminal?'terminal':'page_limit'};
}
export function safeReceivePagination(entries,stopReason='page_limit',failed=false){
  const state=receivePaginationState(entries);
  const allowed=new Set(['terminal','page_limit','row_limit','no_progress','budget','unavailable','not_observed','sequence_unconfirmed','query_failed']);
  return {pages_observed:state.pages_observed,rows_unique:state.rows_unique,terminal:!failed&&state.terminal,
    stop_reason:failed?'query_failed':state.terminal?'terminal':!state.sequence_confirmed?'sequence_unconfirmed':allowed.has(stopReason)?stopReason:'page_limit'};
}
export async function paginateReceive({page,entries,ssr,remaining,drain,inspect,wait,failed=()=>false,maxSteps=5,reserve=6500}){
  const groups=(Array.isArray(ssr)?ssr:[]).find(s=>s.page==='search'&&s.status==='available')?.groups;
  // Only the naturally selected receive tab can paginate. No tab clicks, direct
  // private API calls, signatures, or calls into framework internals are made.
  if(!Array.isArray(groups)||!groups.some(g=>g.scope==='receive'&&g.has_more===true))return {attempted:false,stop_reason:'unavailable'};
  if(typeof page?.mouse?.wheel!=='function')return {attempted:false,stop_reason:'unavailable'};
  let noProgress=0,attempted=false,stop='page_limit';
  for(let step=0;step<maxSteps;step++){
    if(remaining()<=reserve+500){stop='budget';break;}
    if(entries.length>=20){stop='page_limit';break;}
    const prior=receivePaginationState(entries);if(prior.rows_unique>=300){stop='row_limit';break;}
    if(prior.terminal){stop='terminal';break;}
    await inspect();const before=entries.length;attempted=true;
    await page.mouse.wheel(0,1600);await wait(Math.min(300,Math.max(0,remaining()-reserve)));
    await drain();await inspect();
    if(failed()){stop='query_failed';break;}
    if(entries.length===before){if(++noProgress>=2){stop='no_progress';break;}}
    else noProgress=0;
    if(receivePaginationState(entries).terminal){stop='terminal';break;}
  }
  return {attempted,stop_reason:stop};
}
