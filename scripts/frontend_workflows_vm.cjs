// Synthetic October fixtures have a fixed clock; calendar passage is not a regression.
const FixtureNativeDate=Date;
global.Date=class FixtureDate extends FixtureNativeDate {
  constructor(...args){super(...(args.length?args:['2026-10-30T04:00:00Z']));}
  static now(){return FixtureNativeDate.parse('2026-10-30T04:00:00Z');}
};
'use strict';
// Reproducible synthetic UI regressions. No browser, HTTP, NAS or private data.
// Run: node scripts/frontend_workflows_vm.cjs
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync(path.resolve(__dirname,'../app/static/workflows.js'),'utf8');
const appSource=fs.readFileSync(path.resolve(__dirname,'../app/static/app.js'),'utf8');
const parcelCardSource=appSource.slice(appSource.indexOf('function parcelCard('),appSource.indexOf('function healthText('));
const pure={Date,Map,Set,Object,String,Number,Math};vm.createContext(pure);vm.runInContext(source,pure);
const L=pure.FamilyParcelLogic;let checks=0;
function check(fn){fn();checks++;}

// Locker estimates use native source times, never claim automatic platform overdue.
{
 const now=Date.parse('2026-10-28T20:00:00+08:00'),timing={kind:'estimated',basis:'stored_at_estimate',stored_at:'2026-10-28T08:00:00+08:00',deadline_at:'2026-10-29T02:00:00+08:00',reset_observed_at:'',observed_at:'2026-10-28T08:03:00+08:00',reference_hours:18,stale:false,label:'18小时参考',message:'合成18小时参考，以平台为准。'};
 const record={id:'synthetic-locker-clock',status:'pending',absent:false,manual_collected:false,pickup_code:'00123456',pickup_action:{kind:'ready',label:'待取',reason:'合成当前库存'},sources:[{provider:'fengchao',status:'pending',absent:false}],locker_timing:timing};
 const before=JSON.stringify(record);check(()=>assert.match(L.lockerTiming(record,now).caption,/入柜 10-28 08:00 · 约剩 06:00/));check(()=>assert.equal(JSON.stringify(record),before));
 check(()=>assert.match(L.lockerTiming(record,Date.parse(timing.deadline_at)).caption,/参考时间已到 · 待同步/));check(()=>assert.doesNotMatch(L.lockerTiming(record,Date.parse(timing.deadline_at)+3600000).caption,/滞留|超时费/));
 const reset={...record,locker_timing:{...timing,basis:'reset_observed_estimate',reset_observed_at:'2026-10-28T22:00:00+08:00',observed_at:'2026-10-28T22:03:00+08:00',deadline_at:'2026-10-29T16:00:00+08:00'}};
 check(()=>assert.match(L.lockerTiming(reset,Date.parse('2026-10-28T23:00:00+08:00')).caption,/重置后约剩 17:00/));check(()=>assert.match(L.lockerTiming(reset,Date.parse('2026-10-28T23:00:00+08:00')).detail,/发现时间，非实际重置时间/));
 for(const extra of [{kind:'retained',basis:'platform_retained',deadline_at:''},{kind:'awaiting_platform',basis:'awaiting_platform',deadline_at:''},{kind:'unavailable',basis:'stale',deadline_at:'',stale:true}])check(()=>assert.ok(L.lockerTiming({...record,locker_timing:{...timing,...extra}},now)));
 check(()=>assert.match(L.lockerTiming({...record,locker_timing:{...timing,kind:'retained',basis:'platform_retained',deadline_at:''}},now).caption,/平台显示滞留/));
 check(()=>assert.match(L.lockerTiming({...record,locker_timing:{...timing,kind:'awaiting_platform',basis:'awaiting_platform',deadline_at:''}},now).caption,/计时待同步/));
 for(const extra of [{reset_observed_at:timing.observed_at},{stale:true},{reference_hours:'18'},{reference_hours:17},{deadline_at:'2026-10-29T03:00:00+08:00'},{stored_at:'2026-02-30T08:00:00+08:00'},{observed_at:'2026-13-28T08:03:00Z'},{stored_at:'2026-10-28'},{stored_at:'yesterday'},{basis:'reset_observed_estimate'},{kind:'retained'},{kind:'unknown'}, {stale:1},{label:5},{message:'x'.repeat(301)}])check(()=>assert.equal(L.lockerTiming({...record,locker_timing:{...timing,...extra}},now),null));
 for(const extra of [{status:'collected'},{manual_collected:true},{absent:true},{sources:[{provider:'cainiao',status:'pending',absent:false}]},{sources:[{provider:'fengchao',status:'pending',absent:true}]},{pickup_action:{kind:'records_only',label:'收件记录',reason:''}},{locker_timing:undefined}])check(()=>assert.equal(L.lockerTiming({...record,...extra},now),null));
 check(()=>assert.match(L.lockerTiming(record,Date.parse('2026-10-27T01:00:00+08:00')).caption,/计时待同步/));
 // Controlled fresh timing is authoritative for reset, old raw strings remain only history.
 check(()=>assert.equal(L.pickupAttention({...record,pickup_attention:{kind:'retained',provider:'fengchao',label:'合成旧滞留'},sources:[{provider:'fengchao',status:'pending',absent:false,status_raw:'滞留中'}]}),null));
 check(()=>assert.equal(L.pickupAttention({...record,locker_timing:{...timing,kind:'retained',basis:'platform_retained',deadline_at:''}}).kind,'retained'));
 check(()=>assert.equal(L.pickupAttention({...record,locker_timing:{...timing,stale:true},pickup_attention:{kind:'retained',provider:'fengchao',label:'合成旧滞留'}}).kind,'retained'));
}

// Current inventory, transport receipt, and account/query health are separate facts.
{
  const action=kind=>({kind,label:kind==='records_only'?'收件记录':kind==='review'?'状态待核对':'明确待取',reason:'合成来源证据'});
  const stock={id:'synthetic-stock',status:'pending',pickup_code:'01-2-003',pickup_action:action('ready'),location:'合成东门',recipient_phone_ids:['synthetic-person']};
  const before=JSON.stringify(stock);
  check(()=>assert.equal(L.pickupAction(stock).kind,'ready'));
  check(()=>assert.equal(L.currentPickup(stock),true));
  check(()=>assert.equal(L.pickupAction({...stock,pickup_code:''}).kind,'review'));
  check(()=>assert.equal(L.pickupAction({...stock,pickup_action:action('code_missing')}).kind,'review'));
  check(()=>assert.equal(L.pickupAction({...stock,pickup_code:'',pickup_action:action('code_missing')}).kind,'code_missing'));
  check(()=>assert.equal(L.pickupAction({...stock,pickup_action:action('records_only')}).kind,'records_only'));
  check(()=>assert.equal(L.currentPickup({...stock,pickup_action:action('records_only')}),false));
  check(()=>assert.equal(L.displayPickupCode({...stock,pickup_action:action('records_only')}),true));
  for(const status of ['collected','in_transit','unknown','exception',''])for(const kind of ['ready','code_missing','review','records_only','none']){
    const row={...stock,status,pickup_action:action(kind),needs_review:true};
    check(()=>assert.equal(L.pickupAction(row).kind,kind==='review'?'review':'none'));check(()=>assert.equal(L.currentPickup(row),false));
  }
  for(const extra of [{manual_collected:true},{absent:true},{record_kind:'order'}]){
    check(()=>assert.equal(L.pickupAction({...stock,...extra}).kind,'none'));
    check(()=>assert.equal(L.pickupHomeModel([{...stock,...extra}]).totalConfirmed,0));
  }
  for(const flag of ['status_conflict','pickup_code_conflict','owner_conflict','carrier_conflict','manual_override_needs_review'])for(const kind of ['ready','code_missing','records_only']){
    const row={...stock,[flag]:true,pickup_action:action(kind)};
    check(()=>assert.equal(L.pickupAction(row).kind,'review'));
    check(()=>assert.equal(L.pickupHomeModel([row]).totalConfirmed,0));
    check(()=>assert.equal(L.filterParcels([row],{status:'review'}).length,1));
  }
  for(const code of ['', ' ', 'NEEDSMS',' need_sms ','null','None','unknown','undefined','--','暂无','无','待获取','0','-1','true','false',null,0,true,{}]){
    check(()=>assert.equal(L.pickupAction({...stock,pickup_code:code}).kind,'review'));
    check(()=>assert.equal(L.pickupAction({...stock,pickup_code:code,pickup_action:action('code_missing')}).kind,'code_missing'));
    check(()=>assert.equal(L.displayPickupCode({...stock,pickup_code:code}),false));
  }
  for(const code of ['1-2-3','01-02-003','000001','9','A-001'])check(()=>assert.equal(L.pickupAction({...stock,pickup_code:code}).kind,'ready'));
  for(const malformed of [[],true,'ready',3,{}, {kind:'ready'}, {kind:'future',label:'合成',reason:''}, {kind:'ready',label:[],reason:''}, {kind:'ready',label:'合成',reason:2}, {kind:'ready',label:'x'.repeat(81),reason:''}, {kind:'ready',label:'合成',reason:'x'.repeat(601)}]){
    check(()=>assert.equal(L.pickupAction({...stock,pickup_action:malformed}).kind,'review'));
    check(()=>assert.equal(L.pickupHomeModel([{...stock,pickup_action:malformed}]).withCode.length,0));
  }
  const oldCache={...stock,id:'synthetic-cache',pickup_action:undefined,events:[{time:'2010-01-01 10:00',text:'合成旧入柜'}]};
  check(()=>assert.equal(L.pickupAction(oldCache).kind,'review'));
  check(()=>assert.equal(L.displayPickupCode(oldCache),true));
  check(()=>assert.equal(L.pickupHomeModel([oldCache]).review.length,1));
  check(()=>assert.equal(L.pickupHomeModel([oldCache]).historical.length,0));
  const longRetained={...stock,events:oldCache.events,pickup_attention:{kind:'retained',label:'丰巢滞留中'}};
  check(()=>assert.equal(L.historicalPending(longRetained),false));
  check(()=>assert.equal(L.pickupHomeModel([longRetained]).withCode.length,1));
  check(()=>assert.equal(L.filterParcels([longRetained],{status:'pending'}).length,1));
  const record={...stock,id:'synthetic-record',pickup_code:'',pickup_action:action('records_only')};
  const stoppedRecord={...stock,id:'synthetic-retired-code',query_suspended:true,pickup_action:action('records_only')};
  check(()=>assert.equal(L.pickupAction(stoppedRecord).kind,'records_only'));
  check(()=>assert.equal(L.pickupRecord(stoppedRecord),true));check(()=>assert.equal(L.displayPickupCode(stoppedRecord),true));
  check(()=>assert.equal(L.pickupHomeModel([stoppedRecord]).totalConfirmed,0));check(()=>assert.equal(L.pickupHomeModel([stoppedRecord]).review.length,0));check(()=>assert.equal(L.pickupHomeModel([stoppedRecord]).historical.length,1));
  for(const kind of ['ready','code_missing','review','none'])check(()=>assert.equal(L.pickupAction({...stoppedRecord,pickup_action:action(kind)}).kind,'review'));
  for(const dto of [undefined,null,[],{},true,{kind:'records_only',label:3,reason:''},{kind:'records_only',label:'x'.repeat(81),reason:''}])check(()=>assert.equal(L.pickupAction({...stoppedRecord,pickup_action:dto}).kind,'review'));
  for(const flag of ['status_conflict','pickup_code_conflict','owner_conflict','carrier_conflict','manual_override_needs_review'])check(()=>assert.equal(L.pickupAction({...stoppedRecord,[flag]:true}).kind,'review'));
  check(()=>assert.equal(L.pickupRecord(record),true));
  check(()=>assert.equal(L.filterParcels([record],{status:'pending'}).length,0));
  check(()=>assert.equal(L.phoneParcelSummary({id:'synthetic-person'},[record],[]).pending,0));
  const combined=L.pickupHomeModel([stock,record,oldCache,{...stock,id:'missing',pickup_code:'',pickup_action:action('code_missing')},{...stock,id:'completed',status:'collected'}]);
  check(()=>assert.equal(combined.totalConfirmed,2));check(()=>assert.equal(combined.review.length,1));check(()=>assert.equal(combined.historical.length,1));
  check(()=>assert.equal(JSON.stringify(stock),before));
  const manualConflict={...stock,id:'synthetic-manual-conflict',status:'collected',manual_collected:true,pickup_action:{kind:'review',label:'状态需核对',reason:'本人已确认取走，但当前柜机库存仍返回此件，请核对。'}};
  const manualBefore=JSON.stringify(manualConflict),manualModel=L.pickupHomeModel([manualConflict]);
  check(()=>assert.equal(L.pickupAction(manualConflict).kind,'review'));check(()=>assert.equal(L.currentPickup(manualConflict),false));
  check(()=>assert.equal(manualModel.totalConfirmed,0));check(()=>assert.equal(manualModel.review.length,1));check(()=>assert.equal(manualModel.historical.length,0));
  check(()=>assert.equal(L.filterParcels([manualConflict],{status:'review'}).length,1));check(()=>assert.equal(L.filterParcels([manualConflict],{status:'collected'}).length,1));
  for(const status of ['collected','in_transit','unknown','exception']){
    check(()=>assert.equal(L.pickupAction({...manualConflict,status,manual_collected:false}).kind,'review'));
    for(const dto of [null,undefined,[],{kind:'review',label:2,reason:''},{kind:'ready',label:'明确待取',reason:'旧合同'}])check(()=>assert.equal(L.pickupAction({...manualConflict,status,pickup_action:dto}).kind,'none'));
  }
  check(()=>assert.equal(L.pickupAction({...manualConflict,absent:true}).kind,'review'));check(()=>assert.equal(L.pickupAction({...manualConflict,record_kind:'order'}).kind,'none'));
  check(()=>assert.equal(JSON.stringify(manualConflict),manualBefore));
  const allRemoved={...stock,id:'synthetic-all-removed',absent:true,pickup_action:action('records_only')},removedModel=L.pickupHomeModel([allRemoved]);
  check(()=>assert.equal(L.pickupAction(allRemoved).kind,'records_only'));check(()=>assert.equal(removedModel.totalConfirmed,0));check(()=>assert.equal(removedModel.historical.length,1));check(()=>assert.equal(removedModel.review.length,0));
  const removedRisk={...allRemoved,pickup_action:action('review')},removedRiskModel=L.pickupHomeModel([removedRisk]);
  check(()=>assert.equal(L.pickupAction(removedRisk).kind,'review'));check(()=>assert.equal(removedRiskModel.totalConfirmed,0));check(()=>assert.equal(removedRiskModel.review.length,1));check(()=>assert.equal(removedRiskModel.historical.length,0));check(()=>assert.equal(L.filterParcels([removedRisk],{status:'review'}).length,1));
  for(const dto of [undefined,null,[],{},true,{kind:'records_only',label:3,reason:''},action('ready'),action('code_missing')]){
    const oldAbsent={...allRemoved,pickup_action:dto};check(()=>assert.equal(L.pickupAction(oldAbsent).kind,'none'));check(()=>assert.equal(L.pickupHomeModel([oldAbsent]).totalConfirmed,0));check(()=>assert.equal(L.pickupHomeModel([oldAbsent]).review.length,0));check(()=>assert.equal(L.pickupHomeModel([oldAbsent]).historical.length,1));
  }
}

// Explicit synthetic per-scope evidence; no recipient, package state or code is changed.
const scopedStamp='2026-10-26T12:34:56+00:00';
const scopedAccount={id:'synthetic-scoped',provider:'pdd',enabled:true,has_credentials:true,status:'partial',login_state:{kind:'authenticated'},source_scope_revision:2,source_scopes:[{source_scope:'assistant_receive',enabled:true,status:'partial',message:'收件清单本轮10条（首屏，非全量）。',last_attempt:scopedStamp,last_success:scopedStamp},{source_scope:'assistant_pickup',enabled:true,status:'ready',last_attempt:scopedStamp,last_success:scopedStamp}]};
const scopedSource={account_id:'synthetic-scoped',provider:'pdd',source_scope:'assistant_pickup',source_scope_enabled:true,source_scope_status:'ready',last_success:scopedStamp,absent:false};
check(()=>assert.equal(L.scopedPickupSourceReady(scopedSource,scopedAccount),true));
check(()=>assert.equal(L.sourceQueryHealth(scopedSource,scopedAccount).kind,'ready'));
check(()=>assert.equal(L.queryHealth(scopedAccount).kind,'partial'));
for(const extra of [{source_scope:'assistant_receive'},{source_scope_enabled:false},{source_scope_enabled:'true'},{source_scope_status:'partial'},{last_success:''},{last_success:'2026-10-25T12:34:56+00:00'},{last_success:'yesterday'},{absent:true},{provider:'jd'}])check(()=>assert.equal(L.scopedPickupSourceReady({...scopedSource,...extra},scopedAccount),false));
for(const extra of [{enabled:false},{has_credentials:false},{provider:'jd'},{status:'auth_expired'},{status:'verification'},{status:'network_error'},{status:'schema'},{source_scope_revision:0},{source_scope_revision:'2'},{source_scopes:[]},{login_state:{kind:'unconfirmed'}},{login_state:{kind:'expired'}}])check(()=>assert.equal(L.scopedPickupSourceReady(scopedSource,{...scopedAccount,...extra}),false));
for(const kind of ['auth','verification','network','upstream','invalid_response','rate_limit','syncing','waiting'])check(()=>assert.equal(L.scopedPickupSourceReady(scopedSource,{...scopedAccount,query_health:{kind,label:'合成提示',tone:'warning',reason:'合成原因',action:'合成处理'}}),false));
for(const change of [{enabled:false},{status:'partial'},{last_attempt:'2026-10-26T12:34:57+00:00'}]){const account=JSON.parse(JSON.stringify(scopedAccount));Object.assign(account.source_scopes[1],change);check(()=>assert.equal(L.scopedPickupSourceReady(scopedSource,account),false));}
const duplicateScope=JSON.parse(JSON.stringify(scopedAccount));duplicateScope.source_scopes.push({...duplicateScope.source_scopes[1]});check(()=>assert.equal(L.scopedPickupSourceReady(scopedSource,duplicateScope),false));
check(()=>assert.match(L.queryCoverageText([scopedAccount]),/拼多多已启用物流助手/));check(()=>assert.match(L.queryCoverageText([scopedAccount]),/首屏，非全量/));check(()=>assert.match(L.queryCoverageText([scopedAccount]),/独立京东快递 App 的亲友清单尚未接入/));
for(const accounts of [[],[{...scopedAccount,enabled:false}],[{...scopedAccount,source_scope_revision:0}],[{...scopedAccount,source_scopes:scopedAccount.source_scopes.slice(0,1)}]])check(()=>assert.match(L.queryCoverageText(accounts),/京东、拼多多目前查询主号购物订单/));
const scopedRecord={status:'pending',pickup_action:{kind:'ready',label:'明确待取',reason:'合成当前库存'},tracking_number_complete:true,absent:false,manual_collected:false,manual_override_needs_review:false,pickup_code_needs_review:false,status_conflict:true,owner_conflict:false,carrier_conflict:false,pickup_code_conflict:false,sources:[scopedSource],pickup_code_sources:[],pickup_code:'SYNTHETIC-CODE'};
const scopedBefore=JSON.stringify(scopedRecord);check(()=>assert.equal(L.pickupSourceAssessment(scopedRecord,[scopedAccount]).partial.length,0));check(()=>assert.equal(L.pickupSourceAssessment(scopedRecord,[scopedAccount]).trustedPickup,false));check(()=>assert.equal(JSON.stringify(scopedRecord),scopedBefore));
const compoundAccount=JSON.parse(JSON.stringify(scopedAccount));compoundAccount.source_scopes.push({source_scope:'',enabled:false,status:'partial',last_attempt:'2026-10-20T01:00:00Z',last_success:'2026-10-20T01:00:00Z'});
const compoundPU={...scopedSource,source_id:'synthetic-pu-source',health:'partial'};
const compoundReceive={...scopedSource,source_id:'synthetic-receive-source',source_scope:'assistant_receive',source_scope_status:'partial',health:'partial'};
const compoundLegacy={...scopedSource,source_id:'synthetic-shopping-source',source_scope:'',source_scope_enabled:false,source_scope_status:'paused',health:'partial',absent:true,last_success:'2026-10-20T01:00:00Z'};
const compoundRecord={...scopedRecord,id:'synthetic-compound-pickup',title:'合成商品完整名称',tracking_number:'SYNTHETIC-FULL-WAYBILL',needs_review:true,status_conflict:false,sources:[compoundPU,compoundReceive,compoundLegacy],pickup_code_sources:[{...compoundPU,status:'pending',eligible:true,pickup_code:'SYNTHETIC-CODE'}]};
const compoundBefore=JSON.stringify(compoundRecord),compoundAssessment=L.pickupSourceAssessment(compoundRecord,[compoundAccount]);
check(()=>assert.equal(L.sourceQueryHealth(compoundLegacy,compoundAccount).kind,'paused'));check(()=>assert.equal(compoundAssessment.partial.length,1));check(()=>assert.equal(compoundAssessment.paused.length,1));check(()=>assert.equal(compoundAssessment.trustedPickup,true));check(()=>assert.equal(compoundAssessment.sourceOnly,true));check(()=>assert.equal(compoundAssessment.authority,'pdd'));check(()=>assert.equal(L.verifiedPickupNote(compoundAssessment),'当前取件码已核对 · 其他收件清单仅首屏'));check(()=>assert.equal(JSON.stringify(compoundRecord),compoundBefore));
for(const flag of ['status_conflict','owner_conflict','carrier_conflict','pickup_code_conflict','manual_override_needs_review','pickup_code_needs_review','absent','manual_collected'])check(()=>assert.equal(L.pickupSourceAssessment({...compoundRecord,[flag]:true},[compoundAccount]).trustedPickup,false));
check(()=>assert.equal(L.pickupSourceAssessment({...compoundRecord,tracking_number_complete:false},[compoundAccount]).sourceOnly,false));check(()=>assert.equal(L.pickupSourceAssessment({...compoundRecord,pickup_verification:{kind:'receipt_uncertain',label:'合成明确取走状态冲突'}},[compoundAccount]).sourceOnly,false));
for(const extra of [{eligible:false},{status:'collected'},{absent:true},{pickup_code:'SYNTHETIC-DIFFERENT'},{source_scope_status:'partial'},{source_scope_enabled:false},{last_success:'2026-10-20T01:00:00Z'},{source_id:'synthetic-other-entity-source'},{account_id:'synthetic-unmapped-account'}])check(()=>assert.equal(L.pickupSourceAssessment({...compoundRecord,pickup_code_sources:[{...compoundRecord.pickup_code_sources[0],...extra}]},[compoundAccount]).trustedPickup,false));
for(const extra of [{login_state:{kind:'expired'}},{login_state:{kind:'verification'}},{status:'network_error'},{status:'schema'},{enabled:false},{has_credentials:false}])check(()=>assert.equal(L.pickupSourceAssessment(compoundRecord,[{...compoundAccount,...extra}]).trustedPickup,false));
for(const status of ['network_error','schema','auth_expired','verification_required']){const account={...compoundAccount,status,query_health:{kind:'partial',label:'合成旧状态',tone:'warning',reason:'合成旧范围说明',action:'合成保留'}};check(()=>assert.notEqual(L.sourceQueryHealth(compoundLegacy,account).kind,'paused'));check(()=>assert.notEqual(L.sourceQueryHealth(compoundPU,account).kind,'ready'));}
for(const extra of [{source_scope_enabled:'false'},{source_scope_status:'ready'},{source_scope:'synthetic-unknown-scope'}])check(()=>assert.equal(L.scopedSourcePaused({...compoundLegacy,...extra},compoundAccount),false));
check(()=>assert.equal(L.pickupSourceAssessment({...compoundRecord,sources:[compoundPU],pickup_code_sources:compoundRecord.pickup_code_sources},[compoundAccount]).trustedPickup,true));
const retiredAccount={id:'synthetic-retired',provider:'pdd',enabled:false,has_credentials:true,status:'partial',login_state:{kind:'authenticated'}};
const retiredSource={provider:'pdd',account_id:retiredAccount.id,source_id:'synthetic-retired-source',query_suspended:true,health:'paused',absent:true};
const retiredCompound={...compoundRecord,sources:[compoundPU,compoundReceive,retiredSource]};
check(()=>assert.equal(L.retiredSourcePaused(retiredSource,retiredAccount),true));check(()=>assert.equal(L.sourceQueryHealth(retiredSource,retiredAccount).kind,'paused'));check(()=>assert.equal(L.pickupSourceAssessment(retiredCompound,[compoundAccount,retiredAccount]).trustedPickup,true));
for(const extra of [{enabled:true},{enabled:'false'},{enabled:null}])check(()=>assert.equal(L.retiredSourcePaused(retiredSource,{...retiredAccount,...extra}),false));
for(const extra of [{query_suspended:false},{query_suspended:'true'},{health:'partial'},{provider:'jd'}])check(()=>assert.equal(L.retiredSourcePaused({...retiredSource,...extra},retiredAccount),false));

check(()=>assert.equal(L.canonicalPhone('+8619900000001'),'19900000001'));
check(()=>assert.equal(L.canonicalPhone('199****0001'),''));
check(()=>assert.equal(L.canonicalPhone('0001'),''));
check(()=>assert.equal(L.canonicalPhone('199000000011'),''));
check(()=>assert.equal(L.readPhoneVisibility({getItem:()=>null}),true));
check(()=>assert.equal(L.readPhoneVisibility({getItem:()=> 'false'}),false));
check(()=>assert.equal(L.readPhoneVisibility({getItem:()=> 'true'}),true));
check(()=>assert.equal(L.readPhoneVisibility({getItem:()=> 'invalid'}),true));
check(()=>assert.equal(L.readPhoneVisibility({getItem(){throw new Error('synthetic_blocked_storage');}}),true));
const recipientPhone={phone:'199****0001',phone_full:'19900000001',phone_display_kind:'recipient'};
check(()=>assert.equal(L.phoneDisplay(recipientPhone,true),'19900000001'));
check(()=>assert.equal(L.phoneDisplay(recipientPhone,false),'199****0001'));
check(()=>assert.equal(L.phoneDisplay({...recipientPhone,phone_display_kind:'account'},true),'账号 19900000001'));
check(()=>assert.equal(L.phoneDisplay({...recipientPhone,phone_display_kind:'account'},false),'账号 199****0001'));
check(()=>assert.equal(L.phoneDisplay({...recipientPhone,phone_display_kind:'ambiguous'},true),'199****0001'));
check(()=>assert.equal(L.phoneDisplay({...recipientPhone,phone_full:'',phone_display_kind:'platform'},true),'199****0001'));
check(()=>assert.equal(L.phoneDisplay({phone:'隐私号-***-A',phone_full:'',phone_display_kind:'platform'},true),'隐私号-***-A'));
check(()=>assert.equal(L.phoneDisplay({phone:'+8619900000001',phone_full:'',phone_display_kind:'platform'},false),'199****0001'));
check(()=>assert.equal(L.phoneDisplay({...recipientPhone,phone_full:'199000000011'},true),'199****0001'));
check(()=>assert.equal(L.phoneDescriptor({...recipientPhone,phone_display_kind:'platform'}).full,''));
check(()=>assert.equal(L.pickupItemTitle({title:'  合成商品：珐琅茶杯  双杯装  '}),'合成商品：珐琅茶杯 双杯装'));
for(const title of ['',null,{},'   ','平台包裹','京东订单','丰巢包裹','合成快递','合成快递包裹','合成快递快递','SYNTHETIC-WAYBILL'])check(()=>assert.equal(L.pickupItemTitle({title,carrier:'合成快递',tracking_number:'SYNTHETIC-WAYBILL'}),''));
check(()=>assert.equal(L.pickupItemTitle({title:'合成商品：快递收纳盒',carrier:'合成快递'}),'合成商品：快递收纳盒'));
check(()=>{
  const text=L.accountHealthSummary([{enabled:true,status:'partial'},{enabled:true,status:'partial'},{enabled:false,status:'auth_expired'}]);
  assert.match(text,/2 个账号部分查询，已保留取得的包裹/);assert.doesNotMatch(text,/登录|连接/);
});
check(()=>{const text=L.accountHealthSummary([{enabled:true,status:'partial'},{enabled:true,status:'auth_expired'},{enabled:true,status:'network_error'}]);assert.match(text,/1 个账号部分查询/);assert.match(text,/1 个账号需要登录或本人验证/);assert.match(text,/1 个账号查询需核对/);});
check(()=>assert.equal(L.accountHealthSummary([{enabled:true,status:'ready'},{enabled:true,status:'connected'}]),''));
check(()=>assert.equal(L.queryScheduleText({query_intervals:{cainiao:300,fengchao:300,jd:900,pdd:900},interval:900}),'后台最早计划：菜鸟 / 丰巢约 5 分钟，京东 / 拼多多约 15 分钟'));
check(()=>assert.equal(L.queryScheduleText({interval:900}),'后台最早计划约 15 分钟'));
check(()=>assert.equal(L.queryScheduleText({}),'查询节奏由后台安排'));
check(()=>assert.equal(L.queryScheduleText({query_intervals:{cainiao:NaN,fengchao:0,jd:-1,pdd:'900'},interval:900}),'后台最早计划约 15 分钟'));
check(()=>assert.equal(L.queryScheduleText({interval:900},{query_intervals:{fengchao:300}}),'后台最早计划：丰巢约 5 分钟'));
check(()=>assert.equal(L.queryScheduleText({query_intervals:{fengchao:90}}),'后台最早计划：丰巢约 90 秒'));
check(()=>assert.equal(L.queryScheduleText({query_intervals:{cainiao:28800,fengchao:300,jd:28800,pdd:28800}}),'后台最早计划：菜鸟 / 京东 / 拼多多约 8 小时，丰巢约 5 分钟'));
check(()=>assert.equal(L.syncFeedback({message:'合成后台已合并现有任务',accepted:false,coalesced:true}),'合成后台已合并现有任务'));
check(()=>assert.match(L.syncFeedback({status:'queued',accepted:true}),/已排队/));
check(()=>assert.match(L.syncFeedback({status:'coalesced',coalesced:true}),/已有查询任务/));
check(()=>assert.match(L.syncFeedback({status:'cooldown',cooldown:true,retry_after_seconds:23}),/23 秒后再试/));
check(()=>assert.match(L.syncFeedback({status:'cooldown',retry_after_seconds:'23'}),/冷却中/));
check(()=>assert.doesNotMatch(L.syncFeedback({ok:true}),/已开始|正在联网查询/));
check(()=>assert.match(L.syncFeedback({status:'started',accepted:true}),/已接受/));
check(()=>assert.equal(L.refreshProgress({state:'idle',updated_at:'2099-01-01T00:00:00Z'}).text,''));
check(()=>{const progress=L.refreshProgress({state:'running',total:15,completed:3,failed:1,skipped:1,message:'合成丰巢正在查询'});assert.equal(progress.active,true);assert.match(progress.text,/合成丰巢正在查询/);assert.match(progress.text,/已处理 3 \/ 15 个账号/);assert.match(progress.text,/1 个未成功/);assert.match(progress.text,/1 个暂缓/);});
check(()=>assert.equal((L.refreshProgress({state:'running',total:15,completed:3,message:'已处理 3 / 15 个账号；查询失败不会清空原有包裹'}).text.match(/已处理/g)||[]).length,1));
check(()=>assert.equal((L.refreshProgress({state:'running',total:15,completed:3,message:'已处理3/15个账号'}).text.match(/已处理/g)||[]).length,1));
check(()=>assert.match(L.refreshProgress({state:'running',total:15,completed:3,message:'合成旧消息：已处理 2 / 15 个账号'}).text,/已处理 3 \/ 15 个账号/));
check(()=>assert.match(L.refreshProgress({state:'running',total:15,completed:3}).text,/已处理 3 \/ 15 个账号/));
check(()=>assert.doesNotMatch(L.refreshProgress({state:'running',total:2,completed:3}).text,/已处理/));
check(()=>{const progress=L.refreshProgress({state:'completed',total:2,completed:2,failed:1});assert.equal(progress.active,false);assert.match(progress.text,/已结束/);assert.match(progress.text,/1 个未成功/);});
check(()=>assert.equal(L.timelineEntries([{time:'2026-10-21 10:00',text:'合成较早揽收'},{time:'2026-10-22 10:00',text:'合成较新入柜'}])[0].text,'合成较新入柜'));
check(()=>assert.equal(L.timelineEntries([{time:'今天 11:00',text:'合成相对时间在前'},{time:'2026-10-22 12:00',text:'合成绝对时间在后'}])[0].text,'合成相对时间在前'));
check(()=>assert.equal(L.timelineEntries([{time:'',text:'合成未标时间在前'},{time:'2026-10-22 12:00',text:'合成绝对时间在后'}])[0].text,'合成未标时间在前'));
const reusedWaybill={id:'SYNTHETIC_REUSED',status:'collected',status_conflict:true,status_raw:'合成原收件人已取走',collected_at:'2026-03-01 12:34:56',events:[
  {time:'2026-09-20 09:10:11',text:'合成后期异地待领取',stage:'等待取件',stage_origin:'source'},
  {time:'2026-03-01 12:34:56',text:'合成原收件人已取走',stage:'已取走',stage_origin:'source'},
]};
check(()=>assert.equal(L.currentTransportEvent(reusedWaybill).text,'合成原收件人已取走'));
check(()=>assert.equal(L.currentTransportEvent(reusedWaybill).stage,'已取走'));
check(()=>assert.equal(L.timelineEntries(reusedWaybill.events)[0].text,'合成后期异地待领取'));
for(const changed of [{collected_at:''},{status_raw:''},{collected_at:'2026-03-02 12:34:56'},{status_raw:'合成另一收件人已取走'},{events:reusedWaybill.events.slice(0,1)}])check(()=>assert.equal(L.currentTransportEvent({...reusedWaybill,...changed}),null));
for(const changed of [{status:'pending'},{status_conflict:false},{status:'in_transit'}])check(()=>assert.equal(L.currentTransportEvent({...reusedWaybill,...changed}).text,'合成后期异地待领取'));
const completionNow=Date.parse('2026-10-24T08:00:00Z'),completedRecord={status:'collected',manual_collected:false,collected_at:'2026-10-24 10:00:00',events:[]};
check(()=>assert.equal(L.completionDate(completedRecord).origin,'collected_at'));
check(()=>assert.equal(L.completionDate({...completedRecord,events:[{time:'2026-10-23 10:00:00',text:'合成包裹已签收'}]}).time,'2026-10-24 10:00:00'));
for(const field of ['seen_at','updated_at'])check(()=>assert.equal(L.completionDate({status:'collected',collected_at:'',[field]:'2026-10-24 10:00:00',events:[]}),null));
for(const text of ['合成包裹已签收（凭取件码）','合成包裹签收成功','您的快件已取走【合成驿站】，如需联系快递员请在平台查看','合成包裹已取出签收，签收代收点：合成驿站','您已从快递员处取走包裹','合成包裹已送达','合成包裹配送完成','合成包裹派送成功','合成包裹已投递','合成包裹派送至本人'])check(()=>assert.notEqual(L.completionDate({status:'collected',events:[{time:'2026-10-23 10:00:00',text}]}),null));
for(const text of ['订单已完成','交易成功，自动确认收货','快递员已取走包裹，继续派送','配送员已领取快件，正在运输','未本人签收，请核对','包裹尚未妥投','快件已送达配送站','包裹已由驿站代收，请凭码领取','包裹已暂存自提柜','合成包裹已签收，请凭取件码领取','合成包裹已由门卫签收','合成包裹代理签收','合成包裹已签收，等待您领取','合成未确认本人已取走包裹'])check(()=>assert.equal(L.completionDate({status:'collected',events:[{time:'2026-10-23 10:00:00',text}]}),null));
for(const text of ['合成包裹已投递至自提柜','合成包裹已送达代收点','合成包裹已投递，请自提','合成包裹已送达，请自取','合成包裹尚未派送成功','合成包裹没有完成配送','合成包裹非本人签收','合成包裹预计已送达'])check(()=>assert.equal(L.completionDate({status:'collected',events:[{time:'2026-10-23 10:00:00',text}]}),null));
for(const stage of ['配送已完成','已完成配送','派送成功','已派送成功','已投递'])check(()=>assert.equal(L.completionDate({status:'collected',events:[{time:'2026-10-23 10:00:00',text:'合成来源状态',stage,stage_origin:'source'}]}).origin,'transport_event'));
check(()=>assert.equal(L.completionDate({status:'collected',events:[{time:'2026-10-23 10:00:00',text:'合成来源状态',stage:'已取件',stage_origin:'source'}]}),null));
for(const stage_origin of ['derived','unknown',undefined])check(()=>assert.equal(L.completionDate({status:'collected',events:[{time:'2026-10-23 10:00:00',text:'合成来源状态',stage:'已签收',stage_origin}]}),null));
check(()=>assert.equal(L.completionDate({status:'collected',events:[{time:'2026-10-23 10:00:00',text:'合成来源状态',stage:'SIGNED',stage_origin:'source'}]}).origin,'transport_event'));
check(()=>assert.equal(L.completionDate({status:'collected',events:[{time:'2026-10-23 10:00:00',text:'合成包裹已签收',stage:'待取件',stage_origin:'source'}]}),null));
for(const state_scope of ['unmatched_lifecycle','courier_collection'])check(()=>assert.equal(L.completionDate({status:'collected',events:[{time:'2026-10-23 10:00:00',text:'合成包裹已取走',state_scope}]}),null));
for(const time of ['',null,'今天 10:00','2026-02-30 10:00:00','2026-10-23','2026-10-23 24:00:00'])check(()=>assert.equal(L.completionDate({status:'collected',events:[{time,text:'合成包裹已签收'}]}),null));
check(()=>assert.equal(L.completionDate({status:'collected',events:[{time:'',text:'合成包裹已签收'},{time:'2026-10-23 10:00:00',text:'合成包裹已取走'}]}),null));
check(()=>assert.equal(L.completionDate({...completedRecord,manual_collected:true}),null));
check(()=>assert.equal(L.completionDate({...completedRecord,manual_collected:true,events:[{time:'2026-10-23 10:00:00',text:'合成本人已领取包裹'}]}).time,'2026-10-23 10:00:00'));
check(()=>assert.equal(L.completionDate({status:'collected',completion_basis:'native_pickup',events:[{time:'2026-10-23 10:00:00',text:'合成包裹已签收'}]}),null));
check(()=>assert.equal(L.completionDate({status:'collected',completion_basis:'native_pickup',events:[{time:'2026-10-23 10:00:00',text:'合成本人已取走包裹'}]}).origin,'transport_event'));
check(()=>assert.equal(L.completionDate({status:'collected',status_conflict:true,events:[{time:'2026-10-23 10:00:00',text:'合成包裹已签收'}]}),null));
const datedCompleted=[
  {...completedRecord,id:'today-old',collected_at:'2026-10-24 01:00:00'},
  {...completedRecord,id:'yesterday',collected_at:'2026-10-23 23:59:59'},
  {...completedRecord,id:'today-new',collected_at:'2026-10-24T12:00:00Z'},
  {...completedRecord,id:'older',collected_at:'2026-10-22 12:00:00'},
  {...completedRecord,id:'unknown',collected_at:'',seen_at:'2026-10-24T08:00:00Z'},
  {...completedRecord,id:'manual-unknown',manual_collected:true},
  {...completedRecord,id:'pending-not-completed',status:'pending'},
];
const datedBefore=JSON.stringify(datedCompleted),datedGroups=L.completedGroups(datedCompleted,completionNow);
check(()=>assert.equal(JSON.stringify(datedGroups.map(group=>group.label)),JSON.stringify(['今天','昨天','2026年10月22日','日期待确认'])));
check(()=>assert.equal(JSON.stringify(datedGroups[0].records.map(record=>record.id)),JSON.stringify(['today-new','today-old'])));
check(()=>assert.equal(JSON.stringify(datedGroups[3].records.map(record=>record.id)),JSON.stringify(['unknown','manual-unknown'])));
check(()=>assert.equal(JSON.stringify(datedCompleted),datedBefore));
check(()=>assert.equal(L.completedGroups([{...completedRecord,collected_at:'2026-10-23T16:00:00Z'}],completionNow)[0].label,'今天'));
check(()=>assert.equal(L.completedGroups([{...completedRecord,collected_at:'2026-10-23T15:59:59Z'}],completionNow)[0].label,'昨天'));
check(()=>assert.equal(L.completedGroups([{...completedRecord,collected_at:'2025-12-31 23:59:00'}],Date.parse('2026-01-01T08:00:00Z'))[0].label,'昨天'));
check(()=>assert.equal(L.completedGroups([{...completedRecord,collected_at:'2024-02-29 10:00:00'}],Date.parse('2024-03-01T08:00:00Z'))[0].label,'昨天'));
const scopedEvents=[{time:'2026-10-24 19:00:00',text:'合成其他入柜批次已取走',state_scope:'unmatched_lifecycle'},{time:'2026-10-24 18:00:00',text:'合成本次柜机入柜'},{time:'2026-10-24 17:00:00',text:'合成快递员已取件',state_scope:'courier_collection'}];
check(()=>assert.equal(L.timelineEntries(scopedEvents)[0].state_scope,'unmatched_lifecycle'));
check(()=>assert.equal(L.timelineEntries(scopedEvents)[2].state_scope,'courier_collection'));
check(()=>assert.equal(L.timelineEntries([{text:'合成未知范围',state_scope:'<script>untrusted</script>'}])[0].state_scope,''));
check(()=>assert.equal(L.currentTransportEvent({events:scopedEvents,status:'pending'}).text,'合成本次柜机入柜'));
check(()=>assert.equal(L.currentTransportEvent({events:scopedEvents.slice(0,1),status:'pending'}),null));
check(()=>assert.equal(L.currentTransportEvent({events:scopedEvents.slice(2),status:'in_transit'}).state_scope,'courier_collection'));
const attentionBase={status:'pending',pickup_code:'SYNTHETIC-CURRENT',pickup_action:{kind:'ready',label:'明确待取',reason:'合成当前库存'},sources:[{provider:'fengchao',status:'pending',status_raw:'滞留中'}]};
check(()=>assert.equal(L.pickupAttention(attentionBase).kind,'retained'));
check(()=>assert.equal(L.pickupAttention({...attentionBase,pickup_attention:{kind:'retained',label:'丰巢滞留中'},pickup_attention_sources:[{provider:'fengchao',status_text:'滞留中'}]}).label,'丰巢滞留中'));
for(const extra of [{status:'collected'},{status:'in_transit'},{manual_collected:true},{absent:true},{pickup_action:null,events:[{time:'2010-01-01 12:00',text:'合成历史入柜'}]}])check(()=>assert.equal(L.pickupAttention({...attentionBase,...extra}),null));
check(()=>assert.equal(L.pickupAttention({status:'pending',status_raw:'未滞留中',sources:[{provider:'fengchao',status:'pending'}]}),null));
check(()=>assert.equal(L.pickupAttention({status:'pending',status_raw:'滞留中',sources:[{provider:'pdd',status:'pending'}]}),null));
check(()=>assert.equal(L.pickupAttention({status:'pending',sources:[{provider:'fengchao',status:'collected',status_raw:'滞留中'}]}),null));
check(()=>assert.equal(L.pickupAttention({status:'pending',sources:[{provider:'fengchao',absent:true,status_raw:'滞留中'}]}),null));
const pickupUncertainBase={status:'pending',pickup_verification:{kind:'receipt_uncertain',label:'代收签收 · 取走待核实',message:'合成来源仅确认代收签收，尚无本人取走的明确记录。',event_time:'2026-03-10 12:34:56'}};
check(()=>assert.equal(L.pickupVerification(pickupUncertainBase).label,'代收签收 · 取走待核实'));
check(()=>assert.equal(L.pickupVerification(pickupUncertainBase).event_time,'2026-03-10 12:34:56'));
for(const extra of [{status:'collected'},{status:'in_transit'},{status:'unknown'},{status:'exception'},{manual_collected:true},{absent:true},{record_kind:'order'}])check(()=>assert.equal(L.pickupVerification({...pickupUncertainBase,...extra}),null));
for(const pickup_verification of [undefined,null,[],{kind:'other',label:'合成说明',message:'合成文字'},{kind:'receipt_uncertain',label:'',message:'合成文字'},{kind:'receipt_uncertain',label:'合成说明',message:{} }])check(()=>assert.equal(L.pickupVerification({...pickupUncertainBase,pickup_verification}),null));
check(()=>assert.equal(L.pickupVerification({status:'pending',account_status:'partial',needs_review:true,status_raw:'驿站已签收',events:[{time:'2010-01-01',text:'合成代收'}]}),null));
check(()=>assert.equal(L.pickupVerification({status:'pending',sources:[{provider:'fengchao',status:'pending',status_raw:'仍在柜内'}]}),null));
const groupSources=[{provider:'fengchao',label:'合成账号甲',pickup_code:' 7-12-56 ',location:'合成东门丰巢柜'},{provider:'cainiao',label:'合成账号乙',pickup_code:'7-12-56',location:'合成东门丰巢柜'}];
check(()=>{const groups=L.groupedPickupSources({pickup_code_sources:groupSources});assert.equal(groups.length,1);assert.equal(groups[0].sources.length,2);assert.equal(groups[0].code,'7-12-56');});
check(()=>{const groups=L.groupedPickupSources({pickup_code_sources:[...groupSources,{...groupSources[1],location:'合成西门柜'}]});assert.equal(groups.length,1);assert.equal(groups[0].locations.length,2);assert.equal(groups[0].sources.length,3);});
check(()=>assert.equal(L.groupedPickupSources({pickup_code_sources:[...groupSources,{...groupSources[1],pickup_code:'7-12-57'}]}).length,2));
check(()=>{const groups=L.groupedPickupSources({pickup_code_sources:groupSources.map(source=>({...source,location:''}))});assert.equal(groups.length,1);assert.equal(groups[0].sources.length,2);assert.deepEqual(Array.from(groups[0].locations),[]);});
const aliasedPlace={id:'synthetic-aliased-place',status:'pending',location:'合成东门丰巢智能柜',location_display:'合成小区东门丰巢柜',location_group_id:'synthetic-location-group',
  location_aliases:['合成东门丰巢智能柜','合成小区东入口快递柜'],pickup_code:'SYNTHETIC-SAME-CODE',
  pickup_code_sources:[{provider:'fengchao',label:'合成丰巢',location:'合成东门丰巢智能柜',pickup_code:'SYNTHETIC-SAME-CODE',eligible:true,status:'pending'},
    {provider:'cainiao',label:'合成菜鸟',location:'合成小区东入口快递柜',pickup_code:'SYNTHETIC-SAME-CODE',eligible:true,status:'pending'}]};
check(()=>assert.equal(L.locationName(aliasedPlace),'合成小区东门丰巢柜'));
check(()=>assert.equal(L.locationName({location:'原地点',location_display:'   '}),'原地点'));
check(()=>assert.equal(L.locationName({location:'原地点',location_display:{name:'不得猜对象'}}),'原地点'));
check(()=>assert.equal(L.mappedLocation(aliasedPlace,' 合成小区东入口快递柜 '),'合成小区东门丰巢柜'));
check(()=>assert.equal(L.mappedLocation(aliasedPlace,'合成未证明关联的另一柜'),'合成未证明关联的另一柜'));
check(()=>assert.equal(L.pickupPoints(aliasedPlace).length,1));
check(()=>assert.equal(L.pickupPoints(aliasedPlace)[0].type,'fengchao'));
check(()=>assert.equal(L.groupedPickupSources(aliasedPlace).length,1));
check(()=>assert.equal(L.groupedPickupSources(aliasedPlace)[0].sources[1].location,'合成小区东入口快递柜'));
check(()=>assert.equal(L.groupedPickupSources({...aliasedPlace,pickup_code_sources:[aliasedPlace.pickup_code_sources[0],{...aliasedPlace.pickup_code_sources[1],pickup_code:'SYNTHETIC-OTHER-CODE'}]}).length,2));
const unprovenPlace={id:'synthetic-unproven-place',status:'pending',location:'合成未关联西门柜',pickup_code:'SYNTHETIC-SAME-CODE'};
check(()=>assert.equal(L.pickupPoints(unprovenPlace)[0].place,'合成未关联西门柜'));
check(()=>assert.equal(L.filterParcels([aliasedPlace,unprovenPlace],{place:'合成小区东门丰巢柜'}).length,1));
check(()=>assert.equal(L.filterParcels([aliasedPlace,unprovenPlace],{search:'合成小区东入口快递柜'}).length,1));
check(()=>assert.equal(L.filterParcels([aliasedPlace,unprovenPlace],{search:'合成小区东门丰巢柜'}).length,1));
check(()=>{
  const result=L.parsePhoneImport('合成妈妈 +86 19900000001\n19900000002\n合成爸爸,19900000003,合成备注');
  assert.equal(result.errors.length,0);assert.equal(result.rows.length,3);
  assert.equal(result.rows[1].owner,'家人0002');assert.equal(result.rows[2].note,'合成备注');
  assert.equal(Object.hasOwn(result.rows[0],'note'),false);
});
check(()=>{const result=L.parsePhoneImport('合成甲 19900000001\n合成甲 +8619900000001');assert.equal(result.rows.length,1);assert.equal(result.duplicates,1);});
check(()=>assert.equal(L.parsePhoneImport('合成甲 19900000001\n合成乙 +8619900000001').errors.length,1));
check(()=>assert.equal(L.parsePhoneImport('19900000001',[{phone:'19900000001',owner:'合成原归属'}]).errors.length,1));
check(()=>assert.equal(L.parsePhoneImport('合成甲 19900000001 19900000002').errors.length,1));
check(()=>assert.equal(L.parsePhoneImport(Array(101).fill('19900000001').join('\n')).errors[0].row,0));
check(()=>{
  const phone={phone:'19900000001',connections:[
    {account_id:'disabled',provider:'fengchao',status:'ready',enabled:false,has_credentials:false},
    {account_id:'reuse',provider:'fengchao',status:'not_connected',enabled:true},
  ]};assert.equal(L.chooseConnection(phone).account_id,'reuse');
});
check(()=>{
  const phones=[{id:'a',phone:'19900000001',connections:[{account_id:'known',provider:'fengchao',status:'ready',enabled:true,has_credentials:true}]},
                {id:'b',phone:'18811110001',connections:[]}];
  const plan=L.familyQueue(phones);assert.equal(plan.queue.length,1);assert.equal(plan.queue[0].id,'b');
  assert.equal(plan.skipped,1);assert.equal(L.phoneForAccount(phones,'not-mapped'),null);
});
check(()=>{
  const events=L.timelineEntries([{time:'昨天',description:'合成运输',sources:[{provider:'cainiao',label:'合成来源'}]},{text:'合成已下单'}]);
  assert.equal(events[0].time,'昨天');assert.equal(events[0].text,'合成运输');assert.equal(events[1].sources.length,0);
});
check(()=>{assert.equal(L.remainingSeconds(61000,1000),60);assert.equal(L.remainingSeconds(61000,60999),1);assert.equal(L.remainingSeconds(61000,62000),0);});
check(()=>assert.equal(L.timestampText('2026-08-17T03:04:05Z'),'2026-08-17 11:04:05（北京时间）'));
check(()=>assert.equal(L.timestampText('2026-08-17T11:04:05+08:00'),'2026-08-17 11:04:05（北京时间）'));
check(()=>assert.equal(L.timestampText('2026-08-17 11:04:05'),'2026-08-17 11:04:05（来源原文）'));
check(()=>assert.equal(L.timestampText('08-17 11:04'),'08-17 11:04（来源原文）'));
check(()=>assert.equal(L.timestampText('2026-08-17 11:04'),'2026-08-17 11:04（来源原文）'));
check(()=>{for(const value of ['',null,undefined,'   '])assert.equal(L.timestampText(value),'平台未提供');});
check(()=>{
  const seconds=String(Date.parse('2026-08-17T03:04:05Z')/1000),milliseconds=String(Date.parse('2026-08-17T03:04:05Z'));
  for(const value of [seconds,milliseconds,Number(seconds),Number(milliseconds)])assert.equal(L.timestampText(value),'2026-08-17 11:04:05（北京时间）');
});
check(()=>assert.equal(L.timestampText('9999999999999'),'9999999999999（来源原文）'));
check(()=>assert.equal(L.transportTimeMillis('2026-08-17 11:04:05'),Date.parse('2026-08-17T03:04:05Z')));
check(()=>assert.equal(L.transportTimeMillis('2026-08-17T11:04:05+08:00'),Date.parse('2026-08-17T03:04:05Z')));
check(()=>assert.equal(L.transportTimeMillis('2026-08-17 11:04'),Date.parse('2026-08-17T03:04:00Z')));
check(()=>{for(const value of ['昨天','08-17 11:04','2026-02-30 12:00','2026-08-17 24:00','9999999999999',null])assert.equal(L.transportTimeMillis(value),null);});
check(()=>{
  const now=Date.parse('2026-10-22T04:00:00Z'),old=new Date(now-31*86400000).toISOString();
  assert.equal(L.historicalPending({status:'pending',events:[{time:old,text:'合成待取'}]},now),true);
  assert.equal(L.historicalPending({status:'pending',events:[{time:new Date(now-30*86400000).toISOString(),text:'合成待取'}]},now),false);
  assert.equal(L.historicalPending({status:'pending',events:[{time:old,text:'合成历史'},{time:new Date(now-86400000).toISOString(),text:'合成最近'}]},now),false);
  assert.equal(L.historicalPending({status:'pending',events:[{time:'08-17 12:00',text:'合成缺年'}],updated_at:old,seen_at:old,order_events:[{time:old,text:'合成下单'}]},now),false);
  assert.equal(L.historicalPending({status:'pending',events:[{time:old,text:'合成历史'},{time:'',text:'合成无时间新待取'}]},now),false);
  assert.equal(L.historicalPending({status:'pending',events:[{time:old,text:'合成历史'},{time:'昨天',text:'合成相对时间新待取'}]},now),false);
  assert.equal(L.historicalPending({status:'collected',events:[{time:old,text:'合成已取'}]},now),false);
});
check(()=>assert.equal(L.timelineEntries([{text:'合成缺失时间',at:'2026-10-22T00:00:00Z',seen_at:'2026-10-22T00:00:00Z',updated_at:'2026-10-22T00:00:00Z'}])[0].time,''));
check(()=>{
  const event=L.timelineEntries([{time:'2026-10-10 20:28:40',text:'合成代收点投递，收件人凭取件码领取',stage:'已签收',stage_origin:'source'}])[0];
  assert.equal(event.stage,'已签收');assert.equal(event.stages[0].origin,'source');assert.equal(event.time,'2026-10-10 20:28:40');
});
check(()=>assert.deepEqual(JSON.parse(JSON.stringify(L.browserPoint(107.5,231,{left:10,top:20,width:195,height:422},{width:390,height:844}))),{x:195,y:422}));
check(()=>assert.deepEqual(JSON.parse(JSON.stringify(L.browserPoint(1000,-100,{left:10,top:20,width:195,height:422},{width:390,height:844}))),{x:389,y:0}));
check(()=>{for(const viewport of [{width:0,height:844},{width:390,height:5000},{width:1.5,height:844}])assert.equal(L.browserPoint(10,20,{left:0,top:0,width:195,height:422},viewport),null);});
check(()=>{for(const status of ['connected','syncing','ready','partial','upstream_error','network_error','rate_limited'])assert.equal(L.authorized({status,has_credentials:true}),true);});
check(()=>{for(const status of ['auth','auth_expired','verification','verification_required','not_connected'])assert.equal(L.authorized({status,has_credentials:true}),false);});
check(()=>{for(const has_credentials of [undefined,false,0])assert.equal(L.authorized({status:'ready',has_credentials,last_success:'2026-10-22T00:00:00Z'}),false);});
check(()=>assert.equal(L.accountState({enabled:true,has_credentials:true,status:'partial'}).label,'异常'));
check(()=>assert.equal(L.accountState({enabled:false,has_credentials:true,status:'ready'}).label,'已登录'));
check(()=>assert.equal(L.accountState({enabled:true,has_credentials:true,status:'auth_expired'}).label,'登录失效'));
check(()=>assert.equal(L.accountState({enabled:true,has_credentials:true,status:'verification_required'}).label,'需要验证'));
check(()=>assert.equal(L.accountState({enabled:true,has_credentials:false,status:'ready'}).label,'未登录'));
check(()=>assert.equal(L.accountState(null).label,'未登录'));
for(const status of ['partial','incomplete','network','network_error','upstream_error','syncing','connected'])check(()=>{
  const a={enabled:true,has_credentials:true,status,login_state:{kind:'authenticated',label:'IGNORED-QUERY-LABEL'}};
  assert.equal(L.accountState(a).label,'已登录');assert.equal(L.loggedIn(a),true);
});
for(const [kind,label] of [['unconnected','未登录'],['authenticated','已登录'],['expired','登录失效'],['verification','需要验证'],['unconfirmed','异常']])check(()=>assert.equal(L.accountState({has_credentials:true,status:'partial',login_state:{kind,label:'UNTRUSTED'}}).label,label));
check(()=>assert.equal(L.loginState({has_credentials:false,status:'ready',login_state:{kind:'authenticated'}}).label,'未登录'));
check(()=>assert.equal(L.loginState({status:'ready',login_state:{kind:'authenticated'}}).label,'异常'));
check(()=>assert.equal(L.loginState({has_credentials:true,status:'auth_expired',login_state:{kind:'authenticated'}}).label,'登录失效'));
check(()=>assert.equal(L.loginState({has_credentials:true,status:'verification_required',login_state:{kind:'authenticated'}}).label,'需要验证'));
check(()=>assert.equal(L.loginState({has_credentials:true,status:'partial',login_state:{kind:'injected'}}).label,'异常'));
for(const kind of ['expired','verification'])check(()=>{const a={has_credentials:true,status:'network_error',login_state:{kind}};assert.equal(L.authorized(a),false);assert.equal(L.needsReauthorization(a),true);});


check(()=>{const rows=[{id:'a',owner:'合成妈妈',phone:'19900000001'},{id:'b',owner:'合成爸爸',phone:'19900000002'}];assert.deepEqual(Array.from(L.filterFamilyPhones(rows,'妈妈'),row=>row.id),['a']);assert.deepEqual(Array.from(L.filterFamilyPhones(rows,'0002'),row=>row.id),['b']);assert.deepEqual(Array.from(L.filterFamilyPhones(rows,'+86 19900000001'),row=>row.id),['a']);assert.equal(L.filterFamilyPhones(rows,'不存在').length,0);});
check(()=>{
  const phone={id:'phone-a',phone:'19900000001'},accounts=[{id:'explicit-a',phone_id:'phone-a',provider:'pdd'},{id:'explicit-b',phone_id:'phone-a',provider:'pdd'},{id:'masked',phone:'199****0001',owner:'合成同名',provider:'pdd'},{id:'exact-but-not-metadata',phone:'19900000001',provider:'jd'},{id:'other',phone_id:'phone-b',provider:'pdd'}];
  assert.deepEqual(Array.from(L.accountsForPhone(phone,accounts,'pdd'),account=>account.id),['explicit-a','explicit-b']);
  assert.deepEqual(Array.from(L.unassignedAccounts([phone],accounts),account=>account.id),['masked','exact-but-not-metadata','other']);
});
check(()=>assert.deepEqual(Array.from(L.availableFamilyProviders({providers:['pdd','sf','sf','bad<provider>',null],accounts:[{provider:'custom'},null]})),['cainiao','fengchao','jd','pdd','sf','custom']));
check(()=>assert.deepEqual(Array.from(L.availableFamilyProviders({providers:null,accounts:null})),['cainiao','fengchao','jd','pdd']));
{
  const now=Date.parse('2026-10-22T08:00:00Z'),phone={id:'synthetic-phone',phone:'19900000001'},accounts=[{id:'synthetic-cn',phone_id:phone.id,provider:'cainiao',enabled:true,has_credentials:true,status:'ready'}];
  const old=new Date(now-45*86400000).toISOString(),recent=new Date(now-86400000).toISOString();
  const parcels=[
    {id:'merged-two-providers',status:'pending',recipient_phone_ids:[phone.id],sources:[{account_id:'synthetic-cn',provider:'cainiao',status:'pending'},{account_id:'synthetic-fc',provider:'fengchao',status:'pending'}],events:[{text:'合成待取',time:recent}]},
    {id:'merged-two-providers',status:'pending',recipient_phone_ids:[phone.id]},
    {id:'old-pending',status:'pending',recipient_phone_ids:[phone.id],events:[{text:'合成旧待取',time:old}]},
    {id:'in-transit',status:'in_transit',recipient_phone_ids:[phone.id]},
    {id:'signed-old-code',status:'collected',recipient_phone_ids:[phone.id],pickup_code:'SYNTHETIC-OLD'},
    {id:'order-only',record_kind:'order',status:'pending',recipient_phone_ids:[phone.id]},
    {id:'manual-collected',status:'pending',manual_collected:true,recipient_phone_ids:[phone.id]},
    {id:'family-recipient',status:'pending',recipient_phone_ids:['synthetic-other-phone'],sources:[{account_id:'synthetic-cn',status:'pending'}]},
    {id:'privacy-pending',status:'pending',phone:'199****0001',owner:'合成同名',recipient_phone_ids:[],sources:[{account_id:'synthetic-other',status:'pending'},{account_id:'synthetic-cn',status:'pending'}]},
    {id:'absent-old-source',status:'pending',recipient_phone_ids:[],account_id:'synthetic-cn',sources:[{account_id:'synthetic-cn',status:'pending',absent:true},{account_id:'synthetic-other',status:'pending'}]},
    {id:'signed-old-source',status:'pending',recipient_phone_ids:[],account_id:'synthetic-cn',sources:[{account_id:'synthetic-cn',status:'collected'},{account_id:'synthetic-other',status:'pending'}]},
    {id:'unmapped-login-phone',status:'pending',phone:'19900000001',recipient_phone_ids:[],sources:[{account_id:'synthetic-unlinked',status:'pending'}]},
  ];
  for(const parcel of parcels)if(parcel.status==='pending')parcel.pickup_action={kind:parcel.id==='old-pending'?'records_only':'code_missing',label:'合成状态',reason:'合成当前清单证据'};
  const summary=L.phoneParcelSummary(phone,parcels,accounts,now);
  check(()=>assert.equal(summary.pending,1));check(()=>assert.equal(summary.inTransit,1));check(()=>assert.equal(summary.historicalPending,0));
  check(()=>assert.equal(summary.unconfirmedPending,1));check(()=>assert.equal(summary.hasQueryIssue,false));
  check(()=>assert.equal(L.phoneParcelSummary(phone,parcels,[{...accounts[0],status:'partial'}],now).hasQueryIssue,true));
  check(()=>assert.equal(L.phoneParcelSummary(phone,[{id:'conflict',status:'pending',recipient_phone_ids:[phone.id,'other'],owner_conflict:true}],accounts).conflictedPending,1));
  check(()=>assert.equal(L.phoneParcelSummary(phone,[{id:'conflict',status:'pending',recipient_phone_ids:[phone.id,'other']}],accounts).hasQueryIssue,true));
  check(()=>assert.equal(L.phoneParcelSummary(phone,[{id:'no-sources',status:'pending',account_id:'synthetic-cn',recipient_phone_ids:[],pickup_action:{kind:'code_missing',label:'待取',reason:'合成当前库存'}}],accounts).unconfirmedPending,1));
  check(()=>assert.equal(L.phoneParcelSummary(phone,[{id:'no-sources-absent',status:'pending',account_id:'synthetic-cn',recipient_phone_ids:[],absent:true}],accounts).unconfirmedPending,0));
  check(()=>assert.equal(L.phoneParcelSummary({},parcels,accounts).pending,0));
}
check(()=>{
  const phone={phone:'19900000001',connections:[{account_id:'needs-login',provider:'fengchao',status:'not_connected',enabled:true,has_credentials:false},{account_id:'authorized-paused',provider:'fengchao',status:'connected',enabled:false,has_credentials:true}]};
  assert.equal(L.chooseConnection(phone).account_id,'authorized-paused');assert.equal(L.familyQueue([phone]).queue.length,0);assert.equal(L.familyQueue([phone]).pausedCount,1);
});
check(()=>{
  const statuses=['ready','connected','syncing','upstream_error','network_error','auth_expired','verification_required'];
  const phones=statuses.map((status,index)=>({phone:'1990000000'+index,connections:[{account_id:'synthetic-'+index,provider:'fengchao',status,has_credentials:true,enabled:true}]}));
  const plan=L.familyQueue(phones);assert.equal(plan.skipped,5);assert.equal(plan.queue.length,2);assert.equal(plan.readyCount,1);assert.equal(plan.reauthCount,2);
});

function makeContext(phones,settings={}){
  const nodes=new Map(),timers=new Map(),due=new Map(),intervals=new Map();let timerId=0,contentIds=[],now=Date.now();
  class ClockDate extends Date{constructor(...args){super(...(args.length?args:[now]));}static now(){return now;}}
  const baseIds=new Set(['pickup-overview','connection-read-notice','login-error','refresh-changes','pickup-place-chips','manual-pickup-add','pickup-mode-cards','pickup-mode-compact','logistics-context','application','login-screen','modal','modal-title','modal-content','phone-visibility','modal-phone-visibility','import-phones','connect-family','phone-list','parcel-list','account-list','unassigned-account-count','unassigned-summary-count','family-unassigned-jump','family-unassigned-section','unassigned-heading','family-search','family-sort','family-order-edit','family-visible-count','page-title','page-subtitle','filters','search','owner-filter','phone-filter','pickup-type-filter','pickup-place-filter','pickup-sort','reset-pickup-filters','pickup-filter-note','filter-summary','access-mode','access-mode-note','logout','android-release-status','android-release-version','android-release-notes','android-download','refresh','refresh-icon','refresh-label','web-version-notice','web-version-message','health-banner','attention-center','attention-count','attention-details','attention-intro','attention-summary','attention-items','footer-status','service-info','pickup-sync-state','pickup-account-issue','diagnostic-summary','pickup-list','pickup-presentation-button','pickup-layout','pickup-layout-note','family-mode-all','family-mode-connected','family-mode-attention','family-fc-summary','family-query-accounts','pickup-home-count','pickup-home-place','pickup-home-phone','pickup-history-link','historical-filter-count','sync-diagnostics','settings-view']);
  function node(id){const element={id,value:'',textContent:'',innerHTML:'',disabled:false,readOnly:false,checked:false,open:false,dataset:{},attributes:{},
    classList:{values:new Set(),contains(c){return this.values.has(c);},add(c){this.values.add(c);},remove(c){this.values.delete(c);},toggle(c,on){if(on===undefined)on=!this.values.has(c);on?this.values.add(c):this.values.delete(c);}},
    focus(){this.focused=true;},scrollIntoView(options){this.scrollOptions=options;},insertAdjacentHTML(position,html){const target=this.id==='attention-center'&&position==='afterend'?nodes.get('settings-view'):this;target.innerHTML=position==='afterbegin'?html+target.innerHTML:target.innerHTML+html;},querySelector(){return null;},querySelectorAll(){return [];},hasAttribute(name){return Object.hasOwn(this.attributes,name);},setAttribute(name,value){this.attributes[name]=value;this[name]=value;},removeAttribute(name){delete this.attributes[name];delete this[name];},setPointerCapture(){},decode:async()=>{},getBoundingClientRect(){return {left:10,top:20,bottom:442,width:195,height:422};}};
    if(id==='phone-order-list'){let markup='';Object.defineProperty(element,'innerHTML',{get(){return markup;},set(value){markup=value;for(const match of value.matchAll(/<[^>]+\bid="([^"]+)"[^>]*>/g)){const child=node(match[1]);child.disabled=/\bdisabled(?=[\s>])/.test(match[0]);nodes.set(child.id,child);contentIds.push(child.id);}}});}
    return element;
  }
  for(const id of baseIds)nodes.set(id,node(id));nodes.get('application').classList.add('hidden');
  for(const id of ['phone-visibility','modal-phone-visibility'])nodes.get(id).dataset.action='toggle-phone-visibility';
  const stored=new Map(settings.preference===undefined?[]:[['family-parcel-phone-visible',String(settings.preference)]]),storageWrites=[];
  const calls=[],toasts=[],frameCalls=[],revoked=[],connectedIds=[],clickListeners=[],preparedImages=[],scrollCalls=[];let handler=async()=>({}),frameHandler=async()=>({ok:true,blob:async()=>({type:'image/png',arrayBuffer:async()=>new Uint8Array([137,80,78,71,1]).buffer})}),decodeHandler=async()=>{},blobId=0;
  const context={Date:ClockDate,Map,Set,Object,String,Number,Math,Array,Error,Promise,encodeURIComponent,$:selector=>nodes.get(selector.slice(1)),
    state:{phones,accounts:[],parcels:[],orders:[],providers:['fengchao'],counts:{}},
    names:{cainiao:'菜鸟',fengchao:'丰巢',jd:'京东',pdd:'拼多多'},statusNames:{pending:'等待取件',unknown:'待核对'},modalCleanup:null,currentView:'family',scrollX:0,scrollY:0,
    scrollTo(options){scrollCalls.push(options);context.scrollX=options.left??context.scrollX;context.scrollY=options.top??context.scrollY;},
    localStorage:settings.storage||{getItem(key){return stored.get(key)??null;},setItem(key,value){stored.set(key,value);storageWrites.push({key,value});}},
    document:{getElementById(id){if(!nodes.has(id))throw new Error('Missing synthetic DOM node: '+id);return nodes.get(id);},querySelectorAll(selector){return [...nodes.values()].filter(element=>selector==='[data-phone],[data-phone-aria]'?element.hasAttribute('data-phone')||element.hasAttribute('data-phone-aria'):selector==='[data-action="toggle-phone-visibility"]'?element.dataset.action==='toggle-phone-visibility':false);},addEventListener(type,fn){if(type==='click')clickListeners.push(fn);}},
    escapeHtml(value){return String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));},
    timeText:value=>String(value||'未查询'),toast:value=>toasts.push(value),render(){},navigate(){},load:async()=>{},connect:async id=>connectedIds.push(id),
    api:async(url,body,method,signal)=>{calls.push({url,body,method,signal});return handler(url,body,method,signal);},
    fetch:async(url,options)=>{frameCalls.push({url,options});return frameHandler(url,options);},AbortController,
    Image:class{constructor(){preparedImages.push(this);}decode(){return decodeHandler(this);}},
    URL:{createObjectURL(){return 'blob:synthetic-'+(++blobId);},revokeObjectURL(value){revoked.push(value);}},
    setInterval(callback,delay){const id=++timerId;intervals.set(id,{callback,delay,next:now+delay});return id;},clearInterval(id){intervals.delete(id);},
    setTimeout(callback,delay=0){const id=++timerId;timers.set(id,callback);due.set(id,now+delay);return id;},clearTimeout(id){timers.delete(id);due.delete(id);},
    modal(title,html){
      if(context.modalCleanup){const cleanup=context.modalCleanup;context.modalCleanup=null;cleanup();}
      for(const id of contentIds)if(!baseIds.has(id))nodes.delete(id);contentIds=[];
      nodes.get('modal').open=true;context.modalTitle=title;context.modalHtml=html;
      nodes.get('modal-content').innerHTML=html;
      context.FamilyParcelUI?.setModalTitle(nodes.get('modal-title'),title);
      for(const match of html.matchAll(/<[^>]+\bid="([^"]+)"[^>]*>/g)){
        const element=node(match[1]),value=match[0].match(/\bvalue="([^"]*)"/),classes=match[0].match(/\bclass="([^"]*)"/);
        if(value)element.value=value[1];if(classes)classes[1].split(/\s+/).forEach(c=>element.classList.add(c));
        nodes.set(match[1],element);contentIds.push(match[1]);
      }
      const markup=nodes.get('modal-title').innerHTML+html;
      for(const match of markup.matchAll(/<[^>]+\bdata-phone(?:-aria)?(?=[\s>])[^>]*>/g)){
        const element=node('synthetic-phone-'+(++timerId));
        for(const attribute of match[0].matchAll(/\b(data-phone(?:-[\w-]+)?)(?:="([^"]*)")?/g)){
          const value=(attribute[2]||'').replace(/&quot;/g,'"').replace(/&#39;/g,"'").replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&amp;/g,'&');
          element.setAttribute(attribute[1],value);element.dataset[attribute[1].slice(5).replace(/-([a-z])/g,(_,letter)=>letter.toUpperCase())]=value;
        }
        nodes.set(element.id,element);contentIds.push(element.id);
      }
      context.FamilyParcelUI?.refreshPhoneVisibility();
    },
    closeModal(){if(context.modalCleanup){const cleanup=context.modalCleanup;context.modalCleanup=null;cleanup();}nodes.get('modal').open=false;},
  };
  const modalBody=nodes.get('modal-content');let modalMarkup='';modalBody.detailSections=[];
  Object.defineProperty(modalBody,'innerHTML',{get(){return modalMarkup;},set(value){
    modalMarkup=value;context.modalHtml=value;modalBody.detailSections=[];
    for(const match of value.matchAll(/<[^>]+\bid="([^"]+)"[^>]*>/g)){const child=node(match[1]);nodes.set(child.id,child);contentIds.push(child.id);}
    for(const match of value.matchAll(/<details\b[^>]*data-detail-key="([^"]+)"[^>]*>/g)){const section=node('synthetic-detail-'+match[1]);section.dataset.detailKey=match[1];section.open=/\bopen(?=[\s>])/.test(match[0]);modalBody.detailSections.push(section);}
  }});
  modalBody.querySelectorAll=selector=>selector==='details[data-detail-key]'?modalBody.detailSections:[];
  context.window=context;vm.createContext(context);vm.runInContext(source,context);vm.runInContext(parcelCardSource,context);
  async function advance(milliseconds){
    const target=now+milliseconds;let steps=0;
    while(true){
      const next=Math.min(...due.values(),...[...intervals.values()].map(item=>item.next));if(next>target)break;
      if(++steps>10000)throw new Error('Synthetic timer loop exceeded bound');now=next;
      const readyIntervals=[...intervals].filter(([,item])=>item.next<=now);
      for(const [id,item]of readyIntervals){if(!intervals.has(id))continue;item.next+=item.delay;await item.callback();}
      const ready=[...due].filter(([,time])=>time<=now);
      for(const [id]of ready){const callback=timers.get(id);timers.delete(id);due.delete(id);if(callback)await callback();}
    }now=target;
  }
  return {context,nodes,calls,toasts,frameCalls,revoked,connectedIds,storageWrites,stored,preparedImages,scrollCalls,UI:context.FamilyParcelUI,
    setHandler(fn){handler=fn;},timerCount(){return timers.size;},intervalCount(){return intervals.size;},advance,
    async click(dataset){const button=node('synthetic-click');button.dataset=dataset;for(const callback of clickListeners)await callback({target:{closest:()=>button}});},
    setFrameHandler(fn){frameHandler=fn;},
    setDecodeHandler(fn){decodeHandler=fn;},
    async flushTimers(){if(due.size)await advance(Math.max(0,Math.min(...due.values())-now));},
  };
}

// Synthetic current inventory fixtures explicitly carry the server action contract.
// Legacy/cache tests opt out with pickup_action:null.
function sampleParcel(extra={}){return {id:'parcel-1',title:'合成包裹',tracking_number:'SYNTHETIC',status:'unknown',
  pickup_action:extra.status==='pending'?{kind:extra.pickup_code?'ready':'code_missing',label:'合成明确待取',reason:'合成当前库存'}:undefined,
  sources:[{provider:'cainiao',label:'合成来源'}],events:[{time:'2026-10-21 10:00',text:'合成运输',sources:[]}],order_events:[],...extra};}

// One already-merged parcel may carry the same code from a cabinet and two
// assistant scopes with different labels/locations. Group the code once in its
// evidence drawer; keep every source fact and never merge distinct parcels.
{
 const sources=[
  {provider:'fengchao',label:'合成柜机账号',account_id:'synthetic-fc',pickup_code:'00123456',location:'合成东门丰巢柜',status:'pending',eligible:true,event_at:'2026-10-29 08:01:00',seen_at:'2026-10-29T00:02:00Z'},
  {provider:'pdd',label:'合成收件来源',account_id:'synthetic-pdd',source_scope:'assistant_receive',pickup_code:' 00123456 ',location:'合成妈妈驿站',status:'collected',absent:true,event_at:'2026-10-28 18:03:00',seen_at:'2026-10-28T10:04:00Z'},
  {provider:'pdd',label:'合成取件来源',account_id:'synthetic-pdd',source_scope:'assistant_pickup',pickup_code:'00123456',location:'',status:'pending',fallback_eligible:true,event_at:'2026-10-29 08:05:00',seen_at:'2026-10-29T00:06:00Z'},
 ];
 const record=sampleParcel({id:'synthetic-merged-code',status:'pending',pickup_code:'00123456',location:'合成东门丰巢柜',pickup_code_sources:sources}),original=JSON.stringify(record);
 const groups=L.groupedPickupSources(record);
 check(()=>assert.equal(groups.length,1));check(()=>assert.equal(groups[0].code,'00123456'));
 check(()=>assert.equal(groups[0].sources.length,3));check(()=>assert.equal(groups[0].locations.length,2));
 check(()=>assert.equal(JSON.stringify(record),original));
 const view=makeContext([]);view.context.state.parcels=[record];view.UI.renderPickupHome();
 check(()=>assert.equal((view.nodes.get('pickup-list').innerHTML.match(/class="pickup-home-card/g)||[]).length,1));
 view.UI.detail(record.id,undefined,{autoTrace:false});const html=view.context.modalHtml;
 check(()=>assert.equal((html.match(/class="source-pickup-code"/g)||[]).length,1));
 check(()=>assert.equal((html.match(/class="pickup-source-check"/g)||[]).length,3));
 check(()=>assert.match(html,/来源地点不同，以下逐条保留/));
 for(const source of sources){
  check(()=>assert.ok(html.includes(source.label)));
  if(source.location)check(()=>assert.ok(html.includes(source.location)));
  check(()=>assert.ok(html.includes(view.context.FamilyParcelLogic.timestampText(source.event_at))));
  check(()=>assert.ok(html.includes(view.context.FamilyParcelLogic.timestampText(source.seen_at))));
 }
 check(()=>assert.match(html,/当前可取来源/));check(()=>assert.match(html,/历史信息 · 不作为当前取件依据/));
 check(()=>assert.match(html,/最后有效待取码 · 来源查询异常/));check(()=>assert.match(html,/来源未提供具体取件点/));
 check(()=>assert.equal(view.calls.length,0));check(()=>assert.equal(view.frameCalls.length,0));
 const distinct=sampleParcel({...record,id:'synthetic-another-parcel',tracking_number:'SYNTHETIC-OTHER-WAYBILL',carrier:'合成其他承运商'});
 view.context.state.parcels=[record,distinct];view.UI.renderPickupHome();
 check(()=>assert.equal((view.nodes.get('pickup-list').innerHTML.match(/class="pickup-home-card/g)||[]).length,2));
 view.UI.setPickupMode('compact');check(()=>assert.equal((view.nodes.get('pickup-list').innerHTML.match(/class="pickup-home-card/g)||[]).length,2));
 check(()=>assert.equal(L.pickupHomeModel([record,distinct]).totalConfirmed,2));
 check(()=>assert.equal(L.groupedPickupSources({...record,pickup_code_sources:[sources[0],{...sources[0],pickup_code:'123456'}]}).length,2));
 check(()=>assert.equal(L.groupedPickupSources({...record,pickup_code_sources:[sources[0],{...sources[0],pickup_code:'00123457'}]}).length,2));
 check(()=>assert.equal(L.groupedPickupSources({...record,pickup_code_sources:[{...sources[0],pickup_code:'Ab-01'},{...sources[1],pickup_code:'ＡＢ－０１'}]}).length,2));
 check(()=>assert.equal(L.groupedPickupSources({...record,pickup_code_sources:[{...sources[0],pickup_code:'ab12'},{...sources[1],pickup_code:'AB12'}]}).length,2));
 check(()=>assert.equal(L.groupedPickupSources({...record,pickup_code_sources:[{...sources[0],pickup_code:'00123456'},{...sources[1],pickup_code:'００１２３４５６'}]}).length,2));
 check(()=>assert.equal(JSON.stringify(record),original));
}

const pickupSamples=[
  sampleParcel({id:'synthetic-a',status:'pending',owner:'合成家人',location:'合成东门丰巢柜',pickup_code:'1-3-10',recipient_phone_ids:['phone-a','phone-b']}),
  sampleParcel({id:'synthetic-b',status:'pending',owner:'合成家人',location:'合成菜鸟驿站',pickup_code:'1-3-5',recipient_phone_ids:['phone-b']}),
  sampleParcel({id:'synthetic-c',status:'pending',owner:'合成乙',location:'合成便利店',pickup_code:'5-2-3',recipient_phone_ids:[]}),
  sampleParcel({id:'synthetic-d',status:'pending',location:'合成快递柜',pickup_code:'5-1-4',recipient_phone_ids:['phone-a']}),
  sampleParcel({id:'synthetic-e',status:'pending',location:'',pickup_code:'4-2-7',phone:'199****0001',account_id:'phone-a'}),
  sampleParcel({id:'synthetic-f',status:'in_transit',location:'合成地点',pickup_code:'',carrier:'丰巢',recipient_phone_ids:['phone-b']}),
];
check(()=>assert.deepEqual(Array.from(L.recipientPhoneIds({recipient_phone_ids:['a','a','b',null,1,'']})),['a','b']));
check(()=>assert.deepEqual(Array.from(L.recipientPhoneIds({phone:'19900000001',sources:[{phone:'19900000001'}],account_id:'phone-a'})),[]));
for(const [index,type] of [[0,'fengchao'],[1,'station'],[2,'store'],[3,'other'],[5,'other']])check(()=>assert.equal(L.pickupPoints(pickupSamples[index])[0].type,type));
check(()=>assert.equal(L.pickupPoints(pickupSamples[4]).length,0));
check(()=>assert.equal(L.pickupPoints({location:'合成点',carrier:'丰巢',provider:'fengchao'})[0].type,'other'));
check(()=>assert.equal(L.pickupPoints({location:'合成南门',pickup_code_sources:[{provider:'fengchao',location:'合成南门',pickup_code:'SYNTHETIC',eligible:true}]} )[0].type,'fengchao'));
check(()=>assert.equal(L.pickupPoints({location:'合成南门',pickup_code_sources:[{provider:'fengchao',location:'合成南门',pickup_code:'SYNTHETIC',eligible:true,absent:true}]} )[0].type,'other'));
check(()=>assert.equal(L.pickupPoints({status:'collected',location:'合成南门',pickup_code_sources:[{provider:'fengchao',location:'合成南门',pickup_code:'SYNTHETIC',eligible:true}]} )[0].type,'other'));
check(()=>assert.equal(L.pickupPoints({location:'  合成  门店  '})[0].place,'合成 门店'));
check(()=>assert.equal(L.matchesPickupFilters(pickupSamples[4],{}),true));
check(()=>assert.equal(L.matchesPickupFilters(pickupSamples[4],{type:'missing',place:'__missing__'}),true));
check(()=>assert.equal(L.matchesPickupFilters(pickupSamples[0],{type:'missing'}),false));
check(()=>assert.equal(L.matchesPickupFilters(pickupSamples[0],{phoneId:'phone-b'}),true));
check(()=>assert.equal(L.matchesPickupFilters(pickupSamples[0],{phoneId:'__unlinked__'}),false));
check(()=>assert.equal(L.matchesPickupFilters(pickupSamples[4],{phoneId:'phone-a'}),false));
check(()=>assert.equal(L.matchesPickupFilters(pickupSamples[4],{phoneId:'__unlinked__'}),true));
check(()=>assert.equal(L.filterParcels(pickupSamples,{status:'pending',phoneId:'phone-b'}).length,2));
check(()=>assert.equal(L.filterParcels(pickupSamples,{status:'pending',phoneId:'phone-a',type:'fengchao',place:'合成东门丰巢柜',owner:'合成家人',search:'1-3'}).length,1));
check(()=>assert.equal(L.filterParcels(pickupSamples,{status:'pending',phoneId:'phone-a',type:'station'}).length,0));
check(()=>assert.equal(L.filterParcels(pickupSamples,{status:'pending',phoneId:'__unlinked__'}).length,2));
check(()=>assert.deepEqual(Array.from(L.filterParcels(pickupSamples,{status:'pending',sort:'code'}),p=>p.pickup_code),['1-3-5','1-3-10','4-2-7','5-1-4','5-2-3']));
check(()=>assert.deepEqual(Array.from(L.filterParcels(pickupSamples,{status:'pending'}),p=>p.id),pickupSamples.slice(0,5).map(p=>p.id)));
check(()=>assert.equal(pickupSamples[0].pickup_code,'1-3-10'));
check(()=>assert.equal(L.filterParcels([pickupSamples[0]],{phoneId:'phone-a'}).length,1));
check(()=>assert.equal(L.filterParcels([pickupSamples[0]],{phoneId:'phone-b'}).length,1));
check(()=>{const p={location:'合成驿站',pickup_code_sources:[{location:'合成东门丰巢',pickup_code:'SYNTHETIC',eligible:true}]};assert.equal(L.matchesPickupFilters(p,{type:'station',place:'合成东门丰巢'}),false);});
check(()=>assert.ok(L.pickupCodeCompare({id:'a',status:'pending',pickup_code:'1-03-5'},{id:'b',status:'pending',pickup_code:'1-3-10'})<0));
check(()=>assert.ok(L.pickupCodeCompare({id:'a',status:'pending',pickup_code:'9999999999999999999999999'},{id:'b',status:'pending',pickup_code:'10000000000000000000000000'})<0));
check(()=>assert.ok(L.pickupCodeCompare({id:'a',status:'pending',pickup_code:'A-2'},{id:'b',status:'pending',pickup_code:'A-10'})<0));
check(()=>assert.ok(L.pickupCodeCompare({id:'a',status:'pending',pickup_code:'7'},{id:'b',status:'pending',pickup_code:''})<0));
check(()=>assert.ok(L.pickupCodeCompare({id:'a',status:'pending',pickup_code:'7'},{id:'b',status:'collected',pickup_code:'1'})<0));
check(()=>assert.ok(L.pickupCodeCompare({id:'a',status:'pending',pickup_code:'01-02'},{id:'b',status:'pending',pickup_code:'1-2'})<0));
for(const extra of [{status:'collected'},{manual_collected:true},{absent:true}])check(()=>assert.equal(L.displayPickupCode({...pickupSamples[0],...extra}),false));
check(()=>assert.equal(L.displayPickupCode({status:'unknown',pickup_code:'SYNTHETIC',pickup_code_sources:[{pickup_code:'SYNTHETIC',fallback_eligible:true,status:'pending'}]}),true));
check(()=>assert.equal(L.displayPickupCode({status:'unknown',pickup_code:'SYNTHETIC',pickup_code_sources:[{pickup_code:'SYNTHETIC',fallback_eligible:true,status:'pending',absent:true}]}),false));
check(()=>assert.match(L.pickupWarning({pickup_code_conflict:true}),/多个来源/));
check(()=>assert.match(L.pickupWarning({pickup_code_needs_review:true}),/最后有效待取码/));
check(()=>assert.equal(L.pickupWarning({status:'collected',pickup_code_conflict:true}),''));

(async()=>{
  const abortedApi=makeContext([]);let finishAbortedBody,loginScreenCalls=0;
  abortedApi.context.DOMException=DOMException;abortedApi.context.showLogin=()=>{loginScreenCalls++;};
  abortedApi.context.fetch=async()=>({ok:false,status:401,json:()=>new Promise(resolve=>{finishAbortedBody=resolve;})});
  vm.runInContext(appSource.slice(appSource.indexOf('async function api('),appSource.indexOf('function showLogin(')),abortedApi.context);
  const oldApiController=new AbortController(),lateUnauthorized=abortedApi.context.api('/api/auth/synthetic-old/poll',{},undefined,oldApiController.signal);
  await new Promise(resolve=>setImmediate(resolve));oldApiController.abort();finishAbortedBody({detail:'SYNTHETIC_UNAUTHORIZED'});
  await assert.rejects(lateUnauthorized,error=>error.name==='AbortError');check(()=>assert.equal(loginScreenCalls,0));
  abortedApi.context.fetch=async()=>({ok:false,status:401,json:async()=>({detail:'SYNTHETIC_CURRENT_UNAUTHORIZED'})});
  // Dashboard authorization changes are owned by the current load sequence;
  // a late response must not hide a newer successful screen.
  await assert.rejects(abortedApi.context.api('/api/dashboard'),/SYNTHETIC_CURRENT_UNAUTHORIZED/);check(()=>assert.equal(loginScreenCalls,0));
  await assert.rejects(abortedApi.context.api('/api/accounts'),/SYNTHETIC_CURRENT_UNAUTHORIZED/);check(()=>assert.equal(loginScreenCalls,1));

  const refreshView=makeContext([]),preservedRefreshParcel=sampleParcel({seen_at:'2026-10-22T02:00:00Z'});
  refreshView.context.state.accounts=[{id:'synthetic-ready',provider:'fengchao',enabled:true,status:'ready',last_success:'2026-10-22T02:00:00Z'}];
  refreshView.context.state.parcels=[preservedRefreshParcel];refreshView.context.state.interval=900;
  refreshView.UI.renderRefreshStatus();
  check(()=>assert.match(refreshView.nodes.get('footer-status').textContent,/15 分钟/));
  check(()=>assert.doesNotMatch(refreshView.nodes.get('footer-status').textContent,/NaN/));
  check(()=>assert.equal(refreshView.nodes.get('health-banner').classList.contains('hidden'),true));
  refreshView.context.state.query_intervals={cainiao:300,fengchao:300,jd:900,pdd:900};
  refreshView.context.state.refresh={state:'running',message:'合成丰巢来源正在查询',total:15,completed:3,updated_at:'2099-01-01T00:00:00Z'};
  refreshView.UI.renderRefreshStatus();
  check(()=>assert.match(refreshView.nodes.get('health-banner').textContent,/合成丰巢来源正在查询.*已处理 3 \/ 15/));
  check(()=>assert.equal(refreshView.nodes.get('refresh-icon').classList.contains('spinning'),true));
  check(()=>assert.match(refreshView.nodes.get('footer-status').textContent,/丰巢约 5 分钟.*拼多多约 15 分钟/));
  check(()=>assert.equal(preservedRefreshParcel.seen_at,'2026-10-22T02:00:00Z'));
  check(()=>assert.equal(refreshView.context.state.accounts[0].last_success,'2026-10-22T02:00:00Z'));
  check(()=>assert.doesNotMatch(refreshView.context.parcelCard(preservedRefreshParcel),/2099/));
  refreshView.UI.renderServiceInfo({version:'SYNTHETIC',interval:900,mode:'合成后台'});
  check(()=>assert.match(refreshView.nodes.get('service-info').textContent,/丰巢约 5 分钟.*可能延后/));
  check(()=>assert.match(refreshView.nodes.get('service-info').title,/账号最后成功和来源账号查询时间/));
  refreshView.context.state.refresh={state:'completed',total:15,completed:15,failed:1};refreshView.context.state.accounts[0].status='network_error';refreshView.UI.renderRefreshStatus();
  check(()=>assert.equal(refreshView.nodes.get('refresh-icon').classList.contains('spinning'),false));
  check(()=>assert.match(refreshView.nodes.get('health-banner').textContent,/查询需核对，已有包裹继续保留/));
  refreshView.context.state.refresh={state:'failed',message:'合成任务中断，已有结果继续保留'};refreshView.context.state.accounts[0].status='ready';refreshView.UI.renderRefreshStatus();
  check(()=>assert.match(refreshView.nodes.get('health-banner').textContent,/合成任务中断/));check(()=>assert.equal(refreshView.nodes.get('refresh-icon').classList.contains('spinning'),false));
  for(const status of ['started','queued','coalesced','cooldown']){
    const requested=makeContext([]);let loads=0;
    requested.context.load=async()=>{loads++;};requested.setHandler(async()=>({status,accepted:['started','queued'].includes(status),coalesced:status==='coalesced',cooldown:status==='cooldown',message:'合成后端反馈-'+status}));
    await requested.UI.requestRefresh();
    check(()=>assert.equal(requested.toasts.at(-1),'合成后端反馈-'+status));
    check(()=>assert.equal(requested.calls.filter(call=>call.url==='/api/sync').length,1));
    check(()=>assert.equal(loads,1));check(()=>assert.equal(requested.nodes.get('refresh').disabled,false));
  }
  const oldRefresh=makeContext([]);oldRefresh.setHandler(async()=>({ok:true}));await oldRefresh.UI.requestRefresh();
  check(()=>assert.match(oldRefresh.toasts.at(-1),/已提交.*最后成功时间/));
  oldRefresh.context.$=selector=>oldRefresh.nodes.get(selector.slice(1));vm.runInContext(appSource.split('\n').find(line=>line.startsWith("$('#refresh').onclick=")),oldRefresh.context);
  oldRefresh.setHandler(async()=>({status:'coalesced',message:'合成按钮已复用现有任务'}));await oldRefresh.nodes.get('refresh').onclick();check(()=>assert.equal(oldRefresh.toasts.at(-1),'合成按钮已复用现有任务'));
  const waitingRefresh=makeContext([]);let finishRefresh;waitingRefresh.setHandler(()=>new Promise(resolve=>{finishRefresh=resolve;}));
  const firstRefresh=waitingRefresh.UI.requestRefresh();await waitingRefresh.UI.requestRefresh();
  check(()=>assert.equal(waitingRefresh.calls.length,1));check(()=>assert.equal(waitingRefresh.nodes.get('refresh').disabled,true));
  finishRefresh({status:'queued',message:'合成刷新排队'});await firstRefresh;check(()=>assert.equal(waitingRefresh.nodes.get('refresh').disabled,false));
  check(()=>assert.equal(waitingRefresh.nodes.get('refresh-label').textContent,'已排队'));
  check(()=>assert.equal(waitingRefresh.nodes.get('refresh').attributes['aria-busy'],'false'));
  check(()=>assert.equal(waitingRefresh.nodes.get('refresh').dataset.feedback,'accepted'));
  check(()=>assert.doesNotMatch(waitingRefresh.nodes.get('refresh-label').textContent,/完成|成功/));
  await waitingRefresh.advance(4000);check(()=>assert.equal(waitingRefresh.nodes.get('refresh-label').textContent,'查询平台'));
  const visiblyPending=makeContext([]);let acceptPending;
  visiblyPending.setHandler(()=>new Promise(resolve=>{acceptPending=resolve;}));const pendingSubmission=visiblyPending.UI.requestRefresh();
  check(()=>assert.equal(visiblyPending.nodes.get('refresh-label').textContent,'提交中…'));
  check(()=>assert.equal(visiblyPending.nodes.get('refresh').attributes['aria-busy'],'true'));
  check(()=>assert.equal(visiblyPending.nodes.get('refresh').disabled,true));
  check(()=>assert.equal(visiblyPending.nodes.get('refresh-icon').classList.contains('spinning'),true));
  acceptPending({status:'started',accepted:true,message:'合成查询已受理，尚未完成'});await pendingSubmission;
  check(()=>assert.equal(visiblyPending.nodes.get('refresh-label').textContent,'已受理'));
  check(()=>assert.equal(visiblyPending.calls.length,1));
  visiblyPending.context.state.refresh={state:'running',total:2,completed:1};visiblyPending.UI.renderRefreshStatus();
  check(()=>assert.equal(visiblyPending.nodes.get('refresh-label').textContent,'查询中'));
  check(()=>assert.match(visiblyPending.nodes.get('pickup-sync-state').textContent,/1 \/ 2/));
  const acceptedButReadFailed=makeContext([]),acceptedOldParcel=sampleParcel();acceptedButReadFailed.context.state.parcels=[acceptedOldParcel];
  acceptedButReadFailed.context.load=async()=>{throw new Error('合成后续清单读取失败');};acceptedButReadFailed.setHandler(async()=>({status:'queued',accepted:true,message:'合成查询已排队'}));
  const acceptedResult=await acceptedButReadFailed.UI.requestRefresh();
  check(()=>assert.equal(acceptedResult.accepted,true));check(()=>assert.equal(acceptedButReadFailed.nodes.get('refresh-label').textContent,'已排队'));
  check(()=>assert.match(acceptedButReadFailed.toasts.at(-1),/已排队.*清单暂未读取.*继续保留/));
  check(()=>assert.equal(acceptedButReadFailed.context.state.parcels[0],acceptedOldParcel));check(()=>assert.equal(acceptedButReadFailed.calls.length,1));
  const webVersion=makeContext([]);let reloads=0;webVersion.context.location={reload(){reloads++;}};webVersion.context.state.version='0.2.9';webVersion.context.scrollY=321;
  webVersion.UI.renderRefreshStatus();check(()=>assert.equal(webVersion.nodes.get('web-version-notice').classList.contains('hidden'),true));
  webVersion.context.state.version='0.2.10';webVersion.UI.renderRefreshStatus();check(()=>assert.equal(webVersion.nodes.get('web-version-notice').classList.contains('hidden'),false));
  check(()=>assert.match(webVersion.nodes.get('web-version-message').textContent,/0\.2\.10.*当前操作可继续/));
  check(()=>assert.equal(reloads,0));check(()=>assert.equal(webVersion.calls.length,0));check(()=>assert.equal(webVersion.context.scrollY,321));
  webVersion.nodes.get('modal').open=true;await webVersion.click({action:'reload-web-page'});check(()=>assert.equal(reloads,0));check(()=>assert.equal(webVersion.nodes.get('modal').open,true));
  webVersion.nodes.get('modal').open=false;await webVersion.click({action:'reload-web-page'});check(()=>assert.equal(reloads,1));
  webVersion.context.state.version='0.2.9';webVersion.UI.renderRefreshStatus();check(()=>assert.equal(webVersion.nodes.get('web-version-notice').classList.contains('hidden'),true));
  webVersion.context.state.version='<img src=x onerror=alert(1)>';webVersion.UI.renderRefreshStatus();check(()=>assert.equal(webVersion.nodes.get('web-version-notice').classList.contains('hidden'),true));
  const enteringLatest=makeContext([]);enteringLatest.context.state.version='0.2.10';enteringLatest.UI.renderRefreshStatus();check(()=>assert.equal(enteringLatest.nodes.get('web-version-notice').classList.contains('hidden'),true));
  const failedRefresh=makeContext([]),oldResult=sampleParcel();let failedLoads=0;failedRefresh.context.state.parcels=[oldResult];failedRefresh.context.load=async()=>{failedLoads++;};failedRefresh.setHandler(async()=>{throw new Error('合成网络失败，保留原结果');});
  await failedRefresh.UI.requestRefresh();
  check(()=>assert.equal(failedRefresh.context.state.parcels[0],oldResult));check(()=>assert.equal(failedLoads,0));check(()=>assert.equal(failedRefresh.nodes.get('refresh').disabled,false));check(()=>assert.equal(failedRefresh.toasts.at(-1),'合成网络失败，保留原结果'));check(()=>assert.equal(failedRefresh.nodes.get('modal').open,false));
  check(()=>assert.equal(failedRefresh.nodes.get('refresh-label').textContent,'请求未完成'));check(()=>assert.equal(failedRefresh.nodes.get('refresh').dataset.feedback,'error'));
  const verificationView=makeContext([]),verificationRecord=sampleParcel({...pickupUncertainBase,id:'synthetic-pickup-uncertain',pickup_code:'SYNTHETIC-PRESERVED-CODE',seen_at:'2026-10-22T12:54:00Z',events:[{time:'2026-03-10 12:34:56',text:'合成代收签收节点',stage:'已签收',stage_origin:'source'}]});
  const verificationBefore=JSON.stringify(verificationRecord);verificationView.context.state.parcels=[verificationRecord];
  const reusedDetail=makeContext([]);reusedDetail.context.state.parcels=[{...reusedWaybill,title:'合成旧包裹',needs_review:true,status_conflict_message:'合成疑似后期运单复用，保留原取走证据及全部轨迹。',sources:[]}];
  reusedDetail.UI.detail(reusedWaybill.id,undefined,{autoTrace:false});const reusedSummary=reusedDetail.context.modalHtml.split('<ol class="timeline">')[0];
  check(()=>assert.match(reusedSummary,/物流节点：<strong>已取走（平台原文）/));check(()=>assert.doesNotMatch(reusedSummary,/物流节点：<strong>等待取件/));
  check(()=>assert.match(reusedDetail.context.modalHtml,/合成后期异地待领取/));check(()=>assert.match(reusedDetail.context.modalHtml,/合成原收件人已取走/));
  check(()=>assert.match(reusedDetail.context.modalHtml,/合成疑似后期运单复用/));check(()=>assert.equal(reusedDetail.calls.length,0));
  const verificationCard=verificationView.context.parcelCard(verificationRecord);
  check(()=>assert.equal((verificationCard.match(/class="pickup-verification-note"/g)||[]).length,1));
  check(()=>assert.match(verificationCard,/代收签收 · 取走待核实/));check(()=>assert.match(verificationCard,/尚无本人取走的明确记录/));
  check(()=>assert.match(verificationCard,/data-state="pending"/));check(()=>assert.equal(verificationRecord.pickup_code,'SYNTHETIC-PRESERVED-CODE'));
  check(()=>assert.match(verificationView.context.parcelCard({...verificationRecord,events:[{time:new Date(Date.now()-3600000).toISOString(),text:'合成近期代收签收'}]}),/SYNTHETIC-PRESERVED-CODE/));
  check(()=>assert.match(verificationCard,/取件状态：<strong>取走待核实<\/strong>/));
  check(()=>assert.match(verificationCard,/物流时间：<time>2026-03-10 12:34:56/));check(()=>assert.match(verificationCard,/来源账号查询：<time>2026-10-22 20:54:00/));
  check(()=>assert.doesNotMatch(verificationCard,/本次查询：|本人已取走|疑似已取/));
  verificationView.UI.detail(verificationRecord.id,undefined,{autoTrace:false});
  check(()=>assert.equal((verificationView.context.modalHtml.match(/class="pickup-verification-note"/g)||[]).length,1));
  check(()=>assert.match(verificationView.context.modalHtml,/对应物流时间：<time>2026-03-10 12:34:56/));
  check(()=>assert.match(verificationView.context.modalHtml,/来源账号查询：2026-10-22 20:54:00/));
  check(()=>assert.equal(JSON.stringify(verificationRecord),verificationBefore));check(()=>assert.equal(verificationView.calls.length,0));check(()=>assert.equal(verificationView.timerCount(),0));
  const unsafeVerification={...verificationRecord,pickup_verification:{kind:'receipt_uncertain',label:'<img src=x>取走待核实',message:'<script>synthetic()</script>',event_time:'<svg onload=synthetic()>'}};
  const safeVerificationMarkup=verificationView.UI.pickupVerificationMarkup(unsafeVerification,true);
  check(()=>assert.match(safeVerificationMarkup,/&lt;img src=x&gt;/));check(()=>assert.match(safeVerificationMarkup,/&lt;script&gt;/));check(()=>assert.match(safeVerificationMarkup,/&lt;svg/));check(()=>assert.doesNotMatch(safeVerificationMarkup,/<img|<script|<svg/));
  check(()=>assert.doesNotMatch(verificationView.UI.pickupVerificationMarkup({...verificationRecord,pickup_verification:{...verificationRecord.pickup_verification,event_time:''}},true),/对应物流时间/));
  for(const extra of [{status:'collected'},{manual_collected:true},{absent:true},{pickup_verification:null},{pickup_verification:undefined}])check(()=>assert.doesNotMatch(verificationView.context.parcelCard({...verificationRecord,...extra}),/pickup-verification-note/));
  const partialWithoutVerification={...verificationRecord,pickup_verification:null,needs_review:true,account_status:'partial'};verificationView.context.state.parcels=[partialWithoutVerification];verificationView.UI.detail(partialWithoutVerification.id,undefined,{autoTrace:false});
  check(()=>assert.doesNotMatch(verificationView.context.modalHtml,/pickup-verification-note|取走待核实/));
  check(()=>assert.match(verificationView.context.modalHtml,/来源状态或同步结果需要核对/));
  const pickupView=makeContext([{id:'phone-a',owner:'合成甲',phone:'19900000001',connections:[]},{id:'phone-b',owner:'合成乙',phone:'19900000002',connections:[]}]);
  pickupView.context.state.parcels=pickupSamples;pickupView.UI.refreshPickupFilters();
  check(()=>assert.match(pickupView.nodes.get('phone-filter').innerHTML,/value="phone-a"[^>]*>合成甲 · 19900000001/));
  check(()=>assert.match(pickupView.nodes.get('phone-filter').innerHTML,/data-phone-masked="199\*\*\*\*0001"/));
  check(()=>assert.match(pickupView.nodes.get('phone-filter').innerHTML,/未明确关联号码/));
  pickupView.nodes.get('phone-filter').value='phone-a';pickupView.nodes.get('pickup-type-filter').value='station';pickupView.UI.refreshPickupFilters();
  check(()=>assert.equal(pickupView.nodes.get('phone-filter').value,'phone-a'));
  check(()=>assert.match(pickupView.nodes.get('pickup-place-filter').innerHTML,/合成菜鸟驿站/));
  check(()=>assert.doesNotMatch(pickupView.nodes.get('pickup-place-filter').innerHTML,/合成东门丰巢柜/));
  pickupView.nodes.get('pickup-place-filter').value='合成旧地点';pickupView.UI.refreshPickupFilters();
  check(()=>assert.match(pickupView.nodes.get('pickup-place-filter').innerHTML,/合成旧地点">原选地点（当前无匹配）/));
  check(()=>assert.equal(pickupView.nodes.get('pickup-place-filter').value,'合成旧地点'));
  pickupView.UI.refreshPickupFilters(true);check(()=>assert.equal(pickupView.nodes.get('pickup-sort').disabled,true));
  check(()=>assert.equal(pickupView.nodes.get('phone-filter').disabled,false));
  check(()=>assert.match(pickupView.nodes.get('pickup-filter-note').textContent,/订单尚无真实运单/));
  pickupView.UI.refreshPickupFilters(false);check(()=>assert.equal(pickupView.nodes.get('pickup-sort').disabled,false));
  check(()=>assert.match(pickupView.nodes.get('pickup-filter-note').textContent,/隐私号或掩码/));
  pickupView.UI.filterSummary(1);check(()=>assert.match(pickupView.nodes.get('filter-summary').textContent,/1 件包裹.*只计一件/));
  const codeEvidence=sampleParcel({status:'pending',pickup_code:'SYNTHETIC-A',pickup_code_conflict:true,pickup_code_conflict_message:'合成不同有效码，请核对',
    pickup_code_sources:[{provider:'cainiao',label:'合成来源甲',pickup_code:'SYNTHETIC-A',eligible:true,location:'合成驿站',event_at:'2026-08-17 10:00',seen_at:'2026-10-22T00:00:00Z'},
    {provider:'fengchao',label:'合成来源乙',pickup_code:'SYNTHETIC-B',eligible:true,location:'合成丰巢',event_at:'2026-08-17 11:00'},
    {provider:'jd',label:'合成历史来源',pickup_code:'SYNTHETIC-OLD',absent:true,eligible:false}]});
  pickupView.context.state.parcels=[codeEvidence];pickupView.UI.detail(codeEvidence.id,undefined,{autoTrace:false});
  check(()=>assert.match(pickupView.context.modalHtml,/合成不同有效码，请核对/));
  check(()=>assert.equal((pickupView.context.modalHtml.match(/当前可取来源/g)||[]).length,0));
  check(()=>assert.match(pickupView.context.modalHtml,/SYNTHETIC-OLD.*[\s\S]*历史信息 · 不作为当前取件依据/));
  check(()=>assert.match(pickupView.context.modalHtml,/物流时间：<time>2026-08-17 10:00（来源原文）/));
  check(()=>assert.match(pickupView.context.parcelCard(codeEvidence),/上次取件码 · 待核对 · 来源有差异/));
  const fallback={...codeEvidence,pickup_code_conflict:false,pickup_code_needs_review:true,pickup_code_sources:[{pickup_code:'SYNTHETIC-A',fallback_eligible:true,status:'pending',health:'network_error'}]};
  pickupView.context.state.parcels=[fallback];pickupView.UI.detail(fallback.id,undefined,{autoTrace:false});
  check(()=>assert.match(pickupView.context.modalHtml,/最后有效待取码 · 来源查询异常/));
  check(()=>assert.match(pickupView.context.parcelCard(fallback),/最后有效码 · 待核对/));
  const unsafe={...fallback,pickup_code_message:'<img src=x onerror="synthetic()">',pickup_code_sources:[{pickup_code:'<script>synthetic()</script>',location:'<img src=x>',eligible:true}]};
  pickupView.context.state.parcels=[unsafe];pickupView.UI.detail(unsafe.id,undefined,{autoTrace:false});
  check(()=>{assert.match(pickupView.context.modalHtml,/&lt;script&gt;/);assert.doesNotMatch(pickupView.context.modalHtml,/<script>|<img src=x/);});
  pickupView.context.state.parcels=[{...codeEvidence,status:'collected'}];pickupView.UI.detail(codeEvidence.id,undefined,{autoTrace:false});
  check(()=>assert.doesNotMatch(pickupView.context.modalHtml,/当前可取来源/));
  check(()=>assert.doesNotMatch(pickupView.context.parcelCard({...codeEvidence,status:'collected'}),/class="pickup-code"/));
  const multiSource=sampleParcel({sources:[{provider:'fengchao',account_id:'synthetic-fc-a'},{provider:'fengchao',account_id:'synthetic-fc-b'},{provider:'cainiao',account_id:'synthetic-cn'}]});
  const multiSourceCard=pickupView.context.parcelCard(multiSource);
  check(()=>assert.equal((multiSourceCard.match(/<article\b/g)||[]).length,1));
  check(()=>assert.equal((multiSourceCard.match(/class="pill fengchao"/g)||[]).length,1));
  check(()=>assert.equal((multiSourceCard.match(/class="pill cainiao"/g)||[]).length,1));
  check(()=>assert.match(multiSourceCard,/class="pill merged-sources">3 个账号合并/));
  check(()=>assert.match(pickupView.context.parcelCard({...multiSource,trace_sources:[{provider:'jd',account_id:'synthetic-trace-only'}]}),/3 个账号合并/));
  check(()=>assert.doesNotMatch(pickupView.context.parcelCard({...multiSource,trace_sources:[{provider:'jd',account_id:'synthetic-trace-only'}]}),/4 个账号合并|class="pill jd"/));
  check(()=>assert.doesNotMatch(pickupView.context.parcelCard({...multiSource,sources:[multiSource.sources[0]]}),/merged-sources/));
  check(()=>assert.match(pickupView.context.parcelCard({...multiSource,sources:multiSource.sources.map(({account_id,...source})=>source)}),/3 个来源合并/));
  check(()=>assert.match(pickupView.context.parcelCard({...multiSource,sources:[multiSource.sources[0],{...multiSource.sources[0]}]}),/2 个来源合并/));
  check(()=>assert.doesNotMatch(pickupView.context.parcelCard({...multiSource,sources:[multiSource.sources[0],{...multiSource.sources[0]}]}),/2 个账号合并/));
  const groupedView=makeContext([]),groupedRecord=sampleParcel({id:'synthetic-shared-code',status:'pending',pickup_code:'SYNTHETIC-SHARED',location:'合成东门丰巢柜',seen_at:'2026-10-22 12:00',
    pickup_attention:{kind:'retained',label:'丰巢滞留中'},pickup_attention_sources:[{provider:'fengchao',status_text:'滞留中',seen_at:'2026-10-22 12:00'}],
    sources:[{provider:'fengchao',label:'合成丰巢甲',status:'pending',status_raw:'滞留中',seen_at:'2026-10-22 12:00'},{provider:'fengchao',label:'合成丰巢乙',status:'pending',seen_at:'2026-10-22 12:01'}],
    trace_available:true,events:[{time:'2026-10-22 10:00',text:'合成真实入柜',sources:[{provider:'fengchao',label:'合成丰巢甲'}]}],
    pickup_code_sources:[{provider:'fengchao',label:'合成丰巢甲',eligible:true,status:'pending',pickup_code:'SYNTHETIC-SHARED',location:'合成东门丰巢柜',event_at:'2026-10-22 10:00',seen_at:'2026-10-22 12:00'},
      {provider:'fengchao',label:'合成丰巢乙',eligible:true,status:'pending',pickup_code:'SYNTHETIC-SHARED',location:'合成东门丰巢柜',event_at:'2026-10-22 10:01',seen_at:'2026-10-22 12:01'}]});
  groupedView.context.state.parcels=[groupedRecord];groupedView.UI.detail(groupedRecord.id,undefined,{autoTrace:false});
  let groupedHtml=groupedView.context.modalHtml;
  check(()=>assert.equal((groupedHtml.match(/class="source-pickup-code">SYNTHETIC-SHARED/g)||[]).length,1));
  check(()=>assert.match(groupedHtml,/1 个取件码 · 同码来源合并/));
  check(()=>assert.match(groupedHtml,/合成丰巢甲/));check(()=>assert.match(groupedHtml,/合成丰巢乙/));
  check(()=>assert.match(groupedHtml,/物流时间：<time>2026-10-22 10:00（来源原文）/));check(()=>assert.match(groupedHtml,/物流时间：<time>2026-10-22 10:01（来源原文）/));
  check(()=>assert.match(groupedHtml,/来源账号查询：<time>2026-10-22 12:00（来源原文）/));check(()=>assert.match(groupedHtml,/来源账号查询：<time>2026-10-22 12:01（来源原文）/));
  check(()=>assert.ok(groupedHtml.indexOf('<ol class="timeline">')<groupedHtml.indexOf('<details class="pickup-evidence"')));
  check(()=>assert.match(groupedHtml,/丰巢提供入柜 \/ 取件记录，运输过程需补查/));
  check(()=>assert.match(groupedHtml,/id="trace-parcel"[^>]*>补查运输轨迹/));check(()=>assert.equal(groupedView.calls.length,0));
  const retainedCard=groupedView.context.parcelCard(groupedRecord);
  check(()=>assert.match(retainedCard,/parcel-retained/));check(()=>assert.match(retainedCard,/pickup-panel pickup-retained"><div class="pickup-attention" role="status"><span aria-hidden="true">!<\/span>丰巢滞留中/));check(()=>assert.match(retainedCard,/pickup-panel pickup-retained/));
  check(()=>assert.doesNotMatch(retainedCard,/retained-badge|retained-note/));
  check(()=>assert.doesNotMatch(retainedCard,/滞留时间|滞留发生/));check(()=>assert.match(retainedCard,/物流详情 · 1 条/));
  check(()=>assert.doesNotMatch(groupedView.context.parcelCard({...groupedRecord,status:'collected'}),/retained-badge|pickup-retained|class="pickup-code"/));
  const retainedWithoutCode={...groupedRecord,pickup_code:'',pickup_code_sources:[],pickup_action:{kind:'code_missing',label:'明确待取',reason:'合成当前库存无码'}};
  check(()=>assert.match(groupedView.context.parcelCard(retainedWithoutCode),/pickup-panel pickup-retained">[\s\S]*pickup-attention[\s\S]*丰巢滞留中[\s\S]*暂无取件码/));
  groupedView.context.state.parcels=[retainedWithoutCode];groupedView.UI.detail(groupedRecord.id,undefined,{autoTrace:false});
  check(()=>assert.match(groupedView.context.modalHtml,/detail-pickup-panel pickup-panel pickup-retained">[\s\S]*pickup-attention[\s\S]*丰巢滞留中[\s\S]*暂无取件码/));
  check(()=>assert.doesNotMatch(groupedView.context.modalHtml,/retained-badge|retained-note|class="pickup-code detail-pickup"/));
  check(()=>assert.doesNotMatch(groupedView.context.parcelCard({...groupedRecord,pickup_action:null,events:[{time:'2010-01-01 12:00',text:'合成历史入柜'}]}),/pickup-retained|pickup-attention/));
  const maliciousProvider=groupedView.context.parcelCard({...groupedRecord,sources:[{provider:'evil" onclick="synthetic()'}]});
  check(()=>assert.doesNotMatch(maliciousProvider,/class="pill evil"|onclick="synthetic/));check(()=>assert.match(maliciousProvider,/evil&amp;|evil&quot;/));
  for(const extra of [{absent:true},{manual_collected:true},{pickup_action:null,events:[{time:'2010-01-01 10:00',text:'合成较早入柜'}]},
      {pickup_code_sources:groupedRecord.pickup_code_sources.map(source=>({...source,status:'collected'}))}]){
    groupedView.context.state.parcels=[{...groupedRecord,...extra}];groupedView.UI.detail(groupedRecord.id,undefined,{autoTrace:false});
    check(()=>assert.doesNotMatch(groupedView.context.modalHtml,/当前可取来源/));
  }
  groupedView.context.state.parcels=[groupedRecord];groupedView.UI.detail(groupedRecord.id,undefined,{autoTrace:false});
  const augmented={...groupedRecord,events:[{time:'2026-10-22 10:00',text:'合成真实入柜',sources:[{provider:'fengchao',label:'合成丰巢甲'}]},
    {time:'2026-10-21 18:00',text:'合成真实运输',sources:[{provider:'cainiao',label:'合成菜鸟补查'}]}],
    trace_sources:[{provider:'cainiao',label:'合成菜鸟补查',fetched_at:'2026-10-22 12:15',event_count:2}]};
  groupedView.setHandler(async()=>({parcel:augmented,message:'合成只读补查完成'}));await groupedView.nodes.get('trace-parcel').onclick();groupedHtml=groupedView.context.modalHtml;
  check(()=>assert.equal(groupedView.calls.length,1));check(()=>assert.match(groupedHtml,/2 个包裹查询来源 \+ 1 个补充轨迹来源/));
  check(()=>assert.match(groupedHtml,/补充运输轨迹 <span>1 个来源 · 不代表平台包裹覆盖/));
  check(()=>assert.match(groupedHtml,/补查时间：2026-10-22 12:15（来源原文）/));check(()=>assert.doesNotMatch(groupedHtml,/丰巢提供入柜 \/ 取件记录，运输过程需补查/));
  check(()=>assert.equal(groupedView.context.state.parcels[0].sources.length,2));check(()=>assert.equal(groupedView.context.state.parcels[0].status,'pending'));
  await groupedView.flushTimers();check(()=>assert.equal(groupedView.calls.length,1));
  const aliasView=makeContext([]),aliasRecord=sampleParcel({...aliasedPlace});
  aliasView.context.state.parcels=[aliasRecord];aliasView.UI.detail(aliasRecord.id,undefined,{autoTrace:false});
  check(()=>assert.match(aliasView.context.modalHtml,/class="pickup-place">合成小区东门丰巢柜/));
  check(()=>assert.match(aliasView.context.modalHtml,/class="source-evidence location-evidence"[^>]*><summary>查看平台原始地点 <span>2 个原名/));
  check(()=>assert.match(aliasView.context.modalHtml,/平台原始地点：合成东门丰巢智能柜/));
  check(()=>assert.match(aliasView.context.modalHtml,/平台原始地点：合成小区东入口快递柜/));
  check(()=>assert.equal((aliasView.context.modalHtml.match(/class="source-pickup-code">SYNTHETIC-SAME-CODE/g)||[]).length,1));
  aliasView.UI.refreshPickupFilters();
  check(()=>assert.equal((aliasView.nodes.get('pickup-place-filter').innerHTML.match(/value="合成小区东门丰巢柜"/g)||[]).length,1));
  check(()=>assert.doesNotMatch(aliasView.nodes.get('pickup-place-filter').innerHTML,/value="合成小区东入口快递柜"|value="合成东门丰巢智能柜"/));
  aliasView.context.$=selector=>aliasView.nodes.get(selector.slice(1));aliasView.context.selected='pending';
  vm.runInContext(appSource.slice(appSource.indexOf('function renderParcels('),appSource.indexOf('function healthText(')),aliasView.context);
  aliasView.context.state.parcels=[aliasRecord,sampleParcel({...unprovenPlace})];aliasView.context.renderParcels();
  check(()=>assert.equal((aliasView.nodes.get('parcel-list').innerHTML.match(/<article\b/g)||[]).length,2));
  check(()=>assert.equal((aliasView.nodes.get('parcel-list').innerHTML.match(/class="station-group"/g)||[]).length,2));
  aliasView.context.state.parcels=[aliasRecord,{...aliasRecord,id:'synthetic-distinct-physical-parcel',tracking_number:'SYNTHETIC-DIFFERENT-TRACKING'}];aliasView.context.renderParcels();
  check(()=>assert.equal((aliasView.nodes.get('parcel-list').innerHTML.match(/class="station-group"/g)||[]).length,1));
  check(()=>assert.equal((aliasView.nodes.get('parcel-list').innerHTML.match(/<article\b/g)||[]).length,2));
  const unsafeLocation='<img src=x onerror="synthetic()">';
  check(()=>assert.doesNotMatch(aliasView.context.parcelCard({...aliasRecord,location_display:unsafeLocation}),/<img src=x/));
  aliasView.context.state.parcels=[{...aliasRecord,location_display:unsafeLocation,location_aliases:[unsafeLocation,'原始<地点>']}];aliasView.UI.detail(aliasRecord.id,undefined,{autoTrace:false});
  check(()=>assert.match(aliasView.context.modalHtml,/&lt;img src=x onerror=&quot;synthetic\(\)&quot;&gt;/));
  check(()=>assert.match(aliasView.context.modalHtml,/原始&lt;地点&gt;/));check(()=>assert.doesNotMatch(aliasView.context.modalHtml,/<img src=x/));
  pickupView.context.$=selector=>pickupView.nodes.get(selector.slice(1));pickupView.context.selected='pending';
  vm.runInContext(appSource.slice(appSource.indexOf('function renderParcels('),appSource.indexOf('function healthText(')),pickupView.context);
  pickupView.context.state.parcels=pickupSamples;pickupView.context.state.accounts=[{last_success:'2026-10-22T00:00:00Z'}];
  pickupView.context.resetPickupFilters();
  check(()=>assert.equal((pickupView.nodes.get('parcel-list').innerHTML.match(/<article class="parcel-card">/g)||[]).length,5));
  pickupView.nodes.get('phone-filter').value='phone-a';pickupView.context.renderParcels();
  check(()=>assert.equal((pickupView.nodes.get('parcel-list').innerHTML.match(/<article class="parcel-card">/g)||[]).length,2));
  pickupView.nodes.get('phone-filter').value='phone-b';pickupView.context.renderParcels();
  check(()=>assert.equal((pickupView.nodes.get('parcel-list').innerHTML.match(/data-id="synthetic-a">物流详情/g)||[]).length,1));
  pickupView.nodes.get('pickup-type-filter').value='station';pickupView.nodes.get('pickup-place-filter').value='合成菜鸟驿站';pickupView.context.renderParcels();
  check(()=>assert.equal((pickupView.nodes.get('parcel-list').innerHTML.match(/<article class="parcel-card">/g)||[]).length,1));
  check(()=>assert.match(pickupView.nodes.get('parcel-list').innerHTML,/data-id="synthetic-b">物流详情/));
  pickupView.nodes.get('phone-filter').value='phone-a';pickupView.context.renderParcels();
  check(()=>assert.match(pickupView.nodes.get('parcel-list').innerHTML,/data-action="reset-pickup-filters"/));
  check(()=>assert.match(pickupView.nodes.get('filter-summary').textContent,/0 件包裹/));
  pickupView.context.resetPickupFilters();
  for(const id of ['search','owner-filter','phone-filter','pickup-type-filter','pickup-place-filter','pickup-sort'])check(()=>assert.equal(pickupView.nodes.get(id).value,''));
  pickupView.context.state.parcels=pickupSamples.slice(0,5).map(p=>({...p,location:'合成统一驿站'}));pickupView.nodes.get('pickup-sort').value='code';pickupView.context.renderParcels();
  const sortedCards=pickupView.nodes.get('parcel-list').innerHTML;
  check(()=>assert.ok(sortedCards.indexOf('data-id="synthetic-b"')<sortedCards.indexOf('data-id="synthetic-a"')));
  check(()=>assert.ok(sortedCards.indexOf('data-id="synthetic-d"')<sortedCards.indexOf('data-id="synthetic-c"')));
  pickupView.context.state.orders=[{...sampleParcel({id:'synthetic-order-phone-a',record_kind:'order',recipient_phone_ids:['phone-a']}),order_id:'SYNTHETIC-A'},{...sampleParcel({id:'synthetic-order-phone-b',record_kind:'order',recipient_phone_ids:['phone-b']}),order_id:'SYNTHETIC-B'}];
  pickupView.context.selected='orders';pickupView.nodes.get('phone-filter').value='phone-b';pickupView.context.renderParcels();
  check(()=>assert.match(pickupView.nodes.get('parcel-list').innerHTML,/SYNTHETIC-B/));
  check(()=>assert.doesNotMatch(pickupView.nodes.get('parcel-list').innerHTML,/SYNTHETIC-A/));
  check(()=>assert.match(pickupView.nodes.get('filter-summary').textContent,/1 条订单/));
  check(()=>assert.equal(pickupView.nodes.get('pickup-sort').disabled,true));

  const family=makeContext([{id:'family-a',owner:'合成妈妈',phone:'19900000001',connections:[]},{id:'family-b',owner:'合成爸爸',phone:'19900000002',connections:[]}]);
  const stationStage={time:'2026-10-10 20:28:40',text:'合成代收点已投递，收件人凭取件码在驿站领取',stage:'已签收',stage_origin:'source'};
  const stationRecord=sampleParcel({status:'pending',pickup_code:'SYNTHETIC-STATION-CODE',events:[stationStage]});
  const stationCard=family.context.parcelCard(stationRecord);
  check(()=>assert.match(stationCard,/已签收（平台原文）/));check(()=>assert.match(stationCard,/代收点已收，待本人领取/));
  check(()=>assert.match(stationCard,/SYNTHETIC-STATION-CODE/));
  family.context.state.parcels=[stationRecord];family.UI.detail(stationRecord.id,undefined,{autoTrace:false});
  check(()=>assert.match(family.context.modalHtml,/transport-stage.*已签收.*平台原文/));check(()=>assert.match(family.context.modalHtml,/2026-10-10 20:28:40/));
  const derivedStage={...stationStage,stage_origin:'derived'};
  check(()=>assert.match(family.UI.transportStageMarkup(stationRecord,derivedStage),/已签收（轨迹识别）/));
  const conflictingStages={text:'合成同文节点',stages:[{stage:'已签收',origin:'source',label:'合成甲'},{stage:'待取件',origin:'source',label:'合成乙'}]};
  check(()=>assert.match(family.UI.transportStageMarkup(stationRecord,conflictingStages),/已签收（平台原文） \/ 待取件（平台原文）/));
  check(()=>assert.doesNotMatch(family.UI.transportStageMarkup(stationRecord,{text:'合成无标签节点'}),/物流节点：/));
  check(()=>assert.doesNotMatch(family.UI.transportStageMarkup(stationRecord,{...stationStage,stage:'<img src=x onerror=synthetic()>'}),/<img src=x/));
  family.context.state.providers=['cainiao','fengchao','jd','pdd'];
  family.context.state.accounts=[
    {id:'fc-ready',provider:'fengchao',phone_id:'family-a',label:'合成丰巢一',status:'ready',enabled:true,has_credentials:true},
    {id:'fc-partial',provider:'fengchao',phone_id:'family-a',label:'合成丰巢二',status:'partial',enabled:true,has_credentials:true},
    {id:'pdd-partial',provider:'pdd',phone_id:'family-b',label:'合成拼多多',status:'partial',enabled:true,has_credentials:true},
    {id:'unassigned-cn',provider:'cainiao',phone:'19900000001',owner:'合成妈妈',label:'合成菜鸟主号',status:'ready',enabled:true,has_credentials:true},
    {id:'unassigned-jd',provider:'jd',phone:'199****0001',owner:'合成妈妈',label:'合成京东主号',status:'ready',enabled:true,has_credentials:true},
    {id:'unassigned-pdd',provider:'pdd',label:'合成拼多多主号',status:'partial',enabled:true,has_credentials:true},
  ];
  family.UI.renderPhones();family.UI.renderUnassignedAccounts();
  const familyHtml=family.nodes.get('phone-list').innerHTML,unassignedHtml=family.nodes.get('account-list').innerHTML;
  check(()=>assert.equal((familyHtml.match(/class="family-platform-button/g)||[]).length,3));
  check(()=>assert.match(familyHtml,/有 2 个启用查询账号/));
  check(()=>assert.match(familyHtml,/合成丰巢一/));check(()=>assert.match(familyHtml,/合成丰巢二/));
  check(()=>assert.doesNotMatch(familyHtml,/合成菜鸟主号|合成京东主号/));
  check(()=>assert.match(familyHtml,/未登录/));check(()=>assert.doesNotMatch(familyHtml,/data-provider="cainiao"|data-provider="jd"/));check(()=>assert.match(familyHtml,/家人号码用于收件归类/));check(()=>assert.doesNotMatch(familyHtml,/data-action="choose-family-account"/));
  check(()=>assert.match(familyHtml,/19900000001/));check(()=>assert.match(familyHtml,/19900000002/));
  check(()=>assert.equal(family.nodes.get('unassigned-account-count').textContent,'3'));
  check(()=>assert.match(unassignedHtml,/合成菜鸟主号/));check(()=>assert.match(unassignedHtml,/合成京东主号/));
  check(()=>assert.match(unassignedHtml,/异常/));check(()=>assert.equal(family.calls.length,0));
  check(()=>assert.equal(family.nodes.get('unassigned-summary-count').textContent,'3'));check(()=>assert.equal(family.nodes.get('family-unassigned-jump').classList.contains('hidden'),false));
  family.nodes.get('family-search').value='爸爸';family.nodes.get('family-search').oninput();
  check(()=>assert.equal((family.nodes.get('phone-list').innerHTML.match(/class="family-platform-button/g)||[]).length,2));
  check(()=>assert.equal(family.nodes.get('family-visible-count').textContent,'显示 1 / 2 个号码'));
  family.UI.renderPhones();check(()=>assert.equal(family.nodes.get('family-search').value,'爸爸'));
  await family.click({action:'clear-family-search'});check(()=>assert.equal(family.nodes.get('family-search').value,''));
  await family.click({action:'jump-family-unassigned'});check(()=>assert.equal(family.nodes.get('family-unassigned-section').scrollOptions.block,'start'));check(()=>assert.equal(family.nodes.get('unassigned-heading').focused,true));
  await family.UI.connectFamilyPlatform('family-b','pdd');
  check(()=>assert.equal(family.calls.length,0));check(()=>assert.equal(family.connectedIds.length,0));
  check(()=>assert.match(family.context.modalHtml,/异常/));
  check(()=>assert.match(family.context.modalHtml,/data-action="sync-account" data-id="pdd-partial"/));
  await family.UI.connectFamilyPlatform('family-a','fengchao');
  check(()=>assert.match(family.context.modalHtml,/合成丰巢一/));check(()=>assert.match(family.context.modalHtml,/合成丰巢二/));check(()=>assert.equal(family.calls.length,0));
  check(()=>assert.equal(family.context.modalTitle,'丰巢账号管理'));
  check(()=>assert.match(family.context.modalHtml,/class="family-modal-profile".*class="phone-number".*19900000001/));
  family.setHandler(async(url,body)=>{if(url==='/api/accounts')return {id:'new-jd',...body};return {ok:true};});
  await family.UI.connectFamilyPlatform('family-a','jd');
  check(()=>assert.equal(family.calls.length,2));check(()=>assert.equal(family.calls[1].url,'/api/dashboard'));check(()=>assert.equal(family.calls[0].body.phone_id,'family-a'));
  check(()=>assert.equal(family.calls[0].body.phone,'19900000001'));check(()=>assert.deepEqual(family.connectedIds,['new-jd']));
  check(()=>assert.equal(family.calls.some(call=>call.url.endsWith('/sms')),false));
  check(()=>assert.doesNotMatch(family.context.modalHtml,/选择已有京东账号|登录另一个京东账号/));
  family.UI.chooseFamilyAccount('family-a','cainiao');family.nodes.get('family-existing-account').value='unassigned-cn';
  await family.nodes.get('family-assign-existing').onclick();
  check(()=>assert.equal(family.calls.at(-1).url,'/api/accounts/unassigned-cn/identity'));
  check(()=>assert.deepEqual(JSON.parse(JSON.stringify(family.calls.at(-1).body)),{phone_id:'family-a'}));
  check(()=>assert.equal(family.calls.at(-1).method,'PATCH'));check(()=>assert.equal(family.connectedIds.length,1));
  family.UI.assignFamilyAccount('pdd-partial');family.nodes.get('family-account-phone').value='';await family.nodes.get('family-save-identity').onclick();
  check(()=>assert.deepEqual(JSON.parse(JSON.stringify(family.calls.at(-1).body)),{phone_id:null}));
  check(()=>assert.equal(family.context.state.accounts.find(account=>account.id==='pdd-partial').has_credentials,true));
  family.UI.editFamilyPhone('family-a');family.nodes.get('family-edit-owner').value='合成新称呼';family.nodes.get('family-edit-note').value='合成新备注';await family.nodes.get('family-save-phone').onclick();
  check(()=>assert.equal(family.calls.at(-1).url,'/api/phones/family-a'));
  check(()=>assert.deepEqual(JSON.parse(JSON.stringify(family.calls.at(-1).body)),{owner:'合成新称呼',note:'合成新备注'}));
  const canceledCreate=makeContext([{id:'p1',phone:'19900000001',owner:'合成',connections:[]}]);canceledCreate.context.state.providers=['jd'];let finishCreate;
  canceledCreate.setHandler(()=>new Promise(resolve=>{finishCreate=resolve;}));const createPending=canceledCreate.UI.connectFamilyPlatform('p1','jd',true);canceledCreate.context.closeModal();finishCreate({id:'created-after-close'});await createPending;
  check(()=>assert.equal(canceledCreate.connectedIds.length,0));check(()=>assert.equal(canceledCreate.calls.length,1));
  const singleCard=makeContext([{id:'family-fc',phone:'19900000001',owner:'合成',connections:[]}]);
  await singleCard.UI.connectFamilyPlatform('family-fc','fengchao');
  check(()=>assert.equal(singleCard.nodes.get('family-sms-phone').value,'19900000001'));check(()=>assert.equal(singleCard.nodes.get('family-sms-send').disabled,false));check(()=>assert.equal(singleCard.calls.length,1));check(()=>assert.equal(singleCard.calls[0].url,'/api/dashboard'));
  const directCn=makeContext([{id:'cn-new-phone',phone:'19900000001',owner:'合成新号',connections:[]},{id:'cn-old-phone',phone:'19900000002',owner:'合成旧号',connections:[]}]);
  directCn.context.state.providers=['cainiao'];directCn.context.state.accounts=[{id:'existing-cn-other',provider:'cainiao',phone_id:'cn-old-phone',has_credentials:true,status:'ready',enabled:true}];
  directCn.setHandler(async(url,body)=>({id:'created-cn-new',...body}));await directCn.UI.connectFamilyPlatform('cn-new-phone','cainiao');
  check(()=>assert.equal(directCn.calls.length,2));check(()=>assert.equal(directCn.calls[0].url,'/api/accounts'));check(()=>assert.equal(directCn.calls[1].url,'/api/dashboard'));
  check(()=>assert.equal(directCn.calls[0].body.phone_id,'cn-new-phone'));check(()=>assert.deepEqual(directCn.connectedIds,['created-cn-new']));
  check(()=>assert.equal(directCn.context.state.accounts[0].phone_id,'cn-old-phone'));check(()=>assert.equal(directCn.context.state.accounts[0].has_credentials,true));
  const reuseCn=makeContext([{id:'reuse-phone',phone:'19900000001',owner:'合成',connections:[]}]);reuseCn.context.state.providers=['cainiao'];
  reuseCn.context.state.accounts=[{id:'created-but-not-logged',provider:'cainiao',phone_id:'reuse-phone',has_credentials:false,status:'not_connected',enabled:true}];
  await reuseCn.UI.connectFamilyPlatform('reuse-phone','cainiao');
  check(()=>assert.equal(reuseCn.calls.length,0));check(()=>assert.deepEqual(reuseCn.connectedIds,['created-but-not-logged']));

  // Persisted evidence is an explicit management affordance, never a fabricated
  // platform phone inferred from family assignment or a clean login-state badge.
  const savedIdentityPhone={id:'saved-identity-phone',owner:'合成身份家人',phone:'19900000001',connections:[]};
  const savedIdentityAccount={id:'saved-identity-account',provider:'pdd',phone_id:savedIdentityPhone.id,phone:'19900000001',owner:savedIdentityPhone.owner,enabled:true,has_credentials:true,status:'partial',login_state:{kind:'authenticated',label:'已登录',tone:'success'}};
  const savedIdentityView=makeContext([savedIdentityPhone]);savedIdentityView.context.state.providers=['pdd'];savedIdentityView.context.state.accounts=[savedIdentityAccount];
  const evidenceHtml=()=>savedIdentityView.context.modalHtml.match(/<details class="family-account-secondary saved-login-identity">[\s\S]*?<\/details>/)?.[0]||'';
  savedIdentityView.UI.manageFamilyAccount(savedIdentityAccount.id);check(()=>assert.doesNotMatch(savedIdentityView.context.modalHtml,/已保存账号身份/));
  savedIdentityAccount.login_identity={status:'unverified',target_phone:'19900000001',reported_phone:'',account_name:''};savedIdentityView.UI.manageFamilyAccount(savedIdentityAccount.id);
  check(()=>assert.doesNotMatch(savedIdentityView.context.modalHtml,/已保存账号身份/));
  savedIdentityAccount.login_identity={status:'matched',target_phone:'19900000001',reported_phone:'19900000001',account_name:'合成昵称'};savedIdentityView.UI.manageFamilyAccount(savedIdentityAccount.id);
  check(()=>assert.match(evidenceHtml(),/已保存账号身份/));check(()=>assert.match(evidenceHtml(),/平台返回号码：/));check(()=>assert.match(evidenceHtml(),/data-phone-full="19900000001"/));check(()=>assert.match(evidenceHtml(),/平台账号：合成昵称/));check(()=>assert.doesNotMatch(evidenceHtml(),/本人确认归属/));
  check(()=>assert.match(savedIdentityView.context.modalHtml,/connection-state connected">已登录/));check(()=>assert.doesNotMatch(savedIdentityView.context.modalHtml,/详情待补齐|范围未查全/));
  savedIdentityAccount.login_identity={status:'confirmed',target_phone:'19900000001',reported_phone:'',account_name:''};savedIdentityView.UI.manageFamilyAccount(savedIdentityAccount.id);
  check(()=>assert.match(evidenceHtml(),/本人确认归属：/));check(()=>assert.doesNotMatch(evidenceHtml(),/平台返回号码：/));check(()=>assert.match(evidenceHtml(),/不是平台返回手机号的证明/));
  savedIdentityAccount.login_identity={status:'masked_consistent',target_phone:'19900000001',reported_phone:'199****0001',account_name:'平台账号尾号 SYN1'};savedIdentityView.UI.manageFamilyPhone(savedIdentityPhone.id,'pdd');
  check(()=>assert.match(evidenceHtml(),/平台账号尾号 SYN1/));check(()=>assert.match(evidenceHtml(),/>199\*\*\*\*0001<\/span>/));check(()=>assert.match(evidenceHtml(),/不能独立核实完整手机号/));check(()=>assert.doesNotMatch(evidenceHtml(),/data-phone-full="19900000001"/));
  savedIdentityAccount.login_identity={status:'unverified',target_phone:'19900000001',reported_phone:'',account_name:'<img src=x onerror=SYNTHETIC()>'};savedIdentityView.UI.manageFamilyAccount(savedIdentityAccount.id);
  check(()=>assert.match(evidenceHtml(),/昵称或账号尾号不能证明/));check(()=>assert.match(evidenceHtml(),/&lt;img src=x onerror=SYNTHETIC\(\)&gt;/));check(()=>assert.doesNotMatch(evidenceHtml(),/<img src=x/));check(()=>assert.doesNotMatch(evidenceHtml(),/本人确认归属：|平台返回号码：|19900000001/));
  savedIdentityAccount.login_identity={status:'mismatch',target_phone:'19900000001',reported_phone:'19900000002',account_name:'合成其他号'};savedIdentityView.UI.manageFamilyAccount(savedIdentityAccount.id);
  check(()=>assert.match(evidenceHtml(),/与当前登记归属不一致/));check(()=>assert.match(evidenceHtml(),/data-phone-full="19900000002"/));check(()=>assert.match(savedIdentityView.context.modalHtml,/connection-state connected">已登录/));
  savedIdentityView.UI.renderPhones();check(()=>assert.doesNotMatch(savedIdentityView.nodes.get('phone-list').innerHTML,/已保存账号身份|合成其他号/));
  savedIdentityAccount.phone_id='';savedIdentityView.UI.renderUnassignedAccounts();check(()=>assert.doesNotMatch(savedIdentityView.nodes.get('account-list').innerHTML,/已保存账号身份/));
  check(()=>assert.equal(savedIdentityView.calls.length,0));
  const hiddenSavedIdentity=makeContext([savedIdentityPhone],{preference:false});hiddenSavedIdentity.context.state.accounts=[{...savedIdentityAccount,login_identity:{status:'matched',target_phone:'19900000002',reported_phone:'19900000002',account_name:'合成身份'}}];hiddenSavedIdentity.UI.manageFamilyAccount(savedIdentityAccount.id);
  check(()=>assert.match(hiddenSavedIdentity.context.modalHtml,/data-phone-full="19900000002"[^>]*>账号 199\*\*\*\*0002<\/span>/));check(()=>assert.equal(hiddenSavedIdentity.calls.length,0));hiddenSavedIdentity.context.closeModal();savedIdentityView.context.closeModal();

  const fifthPlatform=makeContext([{id:'future-phone',phone:'19900000001',owner:'合成',connections:[]}]);fifthPlatform.context.state.providers=['cainiao','fengchao','jd','pdd','sf'];
  fifthPlatform.context.state.accounts=[{id:'future-account',phone_id:'future-phone',provider:'sf',has_credentials:true,status:'ready',enabled:true}];
  fifthPlatform.UI.renderPhones();
  check(()=>assert.equal((fifthPlatform.nodes.get('phone-list').innerHTML.match(/class="family-platform-button/g)||[]).length,2));
  check(()=>assert.match(fifthPlatform.nodes.get('phone-list').innerHTML,/data-provider="sf"/));check(()=>assert.match(fifthPlatform.nodes.get('phone-list').innerHTML,/查询账号 1/));
  const phoneNavigation=makeContext([{id:'navigate-phone',phone:'19900000001',owner:'合成',connections:[]}]);phoneNavigation.context.$=selector=>phoneNavigation.nodes.get(selector.slice(1));
  let navigatedView='',renderedParcels=0;phoneNavigation.context.navigate=view=>{navigatedView=view;};phoneNavigation.context.renderParcels=()=>{renderedParcels++;};
  phoneNavigation.context.state.parcels=[{id:'navigation-pending',status:'pending',recipient_phone_ids:['navigate-phone']}];
  phoneNavigation.context.state.accounts=[{id:'title-account',phone_id:'navigate-phone',provider:'jd',phone:'199****0001',owner:'错误的旧称呼'}];
  vm.runInContext(appSource.slice(appSource.indexOf('function showFamilyParcels('),appSource.indexOf('function healthText(')),phoneNavigation.context);
  for(const id of ['search','owner-filter','phone-filter','pickup-type-filter','pickup-place-filter','pickup-sort'])phoneNavigation.nodes.get(id).value='stale';
  phoneNavigation.context.showFamilyParcels('navigate-phone','pending');
  check(()=>assert.equal(phoneNavigation.context.selected,'pending'));check(()=>assert.equal(navigatedView,'logistics'));check(()=>assert.equal(renderedParcels,1));
  check(()=>assert.equal(phoneNavigation.nodes.get('phone-filter').value,'navigate-phone'));check(()=>assert.equal(phoneNavigation.nodes.get('search').value,''));check(()=>assert.equal(phoneNavigation.nodes.get('pickup-place-filter').value,''));
  check(()=>assert.equal(phoneNavigation.context.accountPhoneTitle(phoneNavigation.context.state.accounts[0]),'合成 · 19900000001'));
  phoneNavigation.context.showFamilyParcels('navigate-phone','in_transit');check(()=>assert.equal(phoneNavigation.context.selected,'in_transit'));
  phoneNavigation.context.showFamilyParcels('missing-phone','pending');phoneNavigation.context.showFamilyParcels('navigate-phone','collected');check(()=>assert.equal(renderedParcels,2));
  const navFamily=makeContext([]),viewNodes=['parcels','family','logistics','settings'].map(id=>({id:id+'-view',classList:{toggle(name,value){this[name]=value;}}})),navNodes=['parcels','family','logistics','settings'].map(id=>({dataset:{nav:id},classList:{toggle(name,value){this[name]=value;}},setAttribute(name,value){this[name]=value;},removeAttribute(name){delete this[name];}}));
  navFamily.context.$=selector=>navFamily.nodes.get(selector.slice(1));navFamily.context.document.querySelectorAll=selector=>selector==='.view'?viewNodes:navNodes;navFamily.context.scrollTo=()=>{};navFamily.context.currentView='parcels';navFamily.context.loadActivity=()=>{};navFamily.context.loadSettings=()=>{};
  vm.runInContext(appSource.slice(appSource.indexOf('function navigate(view){'),appSource.indexOf('async function loadActivity(')),navFamily.context);navFamily.context.navigate('accounts');
  check(()=>assert.equal(navFamily.context.currentView,'family'));check(()=>assert.equal(viewNodes[1].classList.hidden,false));check(()=>assert.equal(navNodes[1]['aria-current'],'page'));
  check(()=>assert.match(navFamily.nodes.get('page-title').textContent,/家人与账号/));
  let pickupRenders=0,logisticsRenders=0;navFamily.context.renderPickup=()=>{pickupRenders++;};navFamily.context.renderParcels=()=>{logisticsRenders++;};
  for(const destination of ['parcels','logistics','family','settings']){
    navFamily.context.navigate(destination);
    check(()=>assert.equal(navFamily.context.currentView,destination));
    check(()=>assert.equal(viewNodes.filter(node=>!node.classList.hidden).length,1));
    check(()=>assert.equal(navNodes.filter(node=>node['aria-current']==='page').length,1));
    check(()=>assert.equal(navFamily.nodes.get('application').dataset.view,destination));
    check(()=>assert.equal(navFamily.nodes.get('page-title').focused,true));
  }
  check(()=>assert.equal(pickupRenders,1));check(()=>assert.equal(logisticsRenders,1));
  navFamily.context.navigate('activity');check(()=>assert.equal(navFamily.context.currentView,'settings'));check(()=>assert.equal(navFamily.nodes.get('sync-diagnostics').open,true));
  navFamily.context.navigate('not-a-view');check(()=>assert.equal(navFamily.context.currentView,'settings'));
  const indexSource=fs.readFileSync(path.resolve(__dirname,'../app/static/index.html'),'utf8');
  check(()=>assert.doesNotMatch(indexSource,/id="accounts-view"|data-nav="accounts"/));check(()=>assert.equal((indexSource.match(/id="account-list"/g)||[]).length,1));
  for(const destination of ['parcels','logistics','family','settings'])check(()=>assert.equal((indexSource.match(new RegExp('data-nav="'+destination+'"','g'))||[]).length,2));
  const homeSource=indexSource.slice(indexSource.indexOf('<section id="parcels-view"'),indexSource.indexOf('<section id="logistics-view"'));
  check(()=>assert.doesNotMatch(homeSource,/class="stats"|id="filters"|id="search"|id="activity-list"|id="health-banner"/));
  check(()=>assert.match(homeSource,/id="pickup-list"/));check(()=>assert.match(indexSource,/class="skip-link" href="#page-title"/));
  const historicalView=makeContext([]),oldTransport=new Date(Date.now()-45*86400000).toISOString(),freshTransport=new Date(Date.now()-86400000).toISOString();
  const historicalPending=sampleParcel({id:'synthetic-old-pending',status:'pending',pickup_action:{kind:'records_only',label:'收件记录',reason:'合成历史记录，无当前库存'},pickup_code:'TEST-HISTORICAL',events:[{time:oldTransport,text:'合成历史代收'}]}),currentPending=sampleParcel({id:'synthetic-current-pending',status:'pending',events:[{time:freshTransport,text:'合成当前待取'}]}),untimedPending=sampleParcel({id:'synthetic-untimed-pending',status:'pending',events:[{text:'合成未返回时间'}],updated_at:oldTransport,seen_at:oldTransport});
  historicalView.context.state.parcels=[historicalPending,currentPending,untimedPending];historicalView.context.selected='pending';historicalView.context.$=selector=>historicalView.nodes.get(selector.slice(1));
  vm.runInContext(appSource.slice(appSource.indexOf('function renderParcels(){'),appSource.indexOf('function parcelCard(')),historicalView.context);historicalView.context.renderParcels();
  const historicalList=historicalView.nodes.get('parcel-list').innerHTML;
  check(()=>assert.doesNotMatch(historicalList,/historical-pending|synthetic-old-pending|TEST-HISTORICAL/));
  check(()=>assert.match(historicalList,/synthetic-current-pending/));check(()=>assert.match(historicalList,/synthetic-untimed-pending/));
  historicalView.UI.detail('synthetic-old-pending');
  check(()=>assert.match(historicalView.context.modalHtml,/历史取件码/));check(()=>assert.match(historicalView.context.modalHtml,/TEST-HISTORICAL/));
  check(()=>assert.equal(historicalPending.status,'pending'));check(()=>assert.equal(historicalView.calls.length,0));
  historicalView.context.selected='all';historicalView.context.renderParcels();
  check(()=>assert.match(historicalView.nodes.get('parcel-list').innerHTML,/data-id="synthetic-old-pending"/));
  historicalView.context.selected='historical';historicalView.context.renderParcels();
  check(()=>assert.match(historicalView.nodes.get('parcel-list').innerHTML,/data-id="synthetic-old-pending"/));
  check(()=>assert.doesNotMatch(historicalView.nodes.get('parcel-list').innerHTML,/synthetic-current-pending|synthetic-untimed-pending/));
  check(()=>assert.match(indexSource,/id="historical-filter-count"/));

  const completionView=makeContext([]);
  completionView.context.state.parcels=datedCompleted.map(record=>sampleParcel(record));completionView.context.selected='collected';completionView.context.$=selector=>completionView.nodes.get(selector.slice(1));
  vm.runInContext(appSource.slice(appSource.indexOf('function renderParcels(){'),appSource.indexOf('function parcelCard(')),completionView.context);completionView.context.renderParcels();
  const completionHtml=completionView.nodes.get('parcel-list').innerHTML;
  check(()=>assert.equal((completionHtml.match(/class="station-group completion-day-group"/g)||[]).length,4));
  for(const day of ['2026-10-24','2026-10-23','2026-10-22','unknown'])check(()=>assert.match(completionHtml,new RegExp('data-completion-day="'+day+'"')));
  check(()=>assert.match(completionHtml,/日期待确认/));check(()=>assert.match(completionHtml,/本人确认已取/));
  check(()=>assert.ok(completionHtml.indexOf('data-id="today-new"')<completionHtml.indexOf('data-id="today-old"')));
  check(()=>assert.doesNotMatch(completionHtml,/data-id="pending-not-completed"/));check(()=>assert.equal(completionView.calls.length,0));
  completionView.context.selected='all';completionView.context.renderParcels();
  check(()=>assert.doesNotMatch(completionView.nodes.get('parcel-list').innerHTML,/completion-day-group|data-completion-day/));
  check(()=>assert.match(indexSource,/\/static\/app\.js\?v=0\.2\.41/));check(()=>assert.match(indexSource,/\/static\/workflows\.js\?v=0\.2\.41/));

  const homeView=makeContext([{id:'synthetic-family',owner:'合成家人',phone:'19900000001'}]);
  const homeCurrent=sampleParcel({id:'synthetic-current-code',status:'pending',owner:'合成家人',location:'合成东门柜',pickup_code:'TEST-CURRENT-123',recipient_phone_ids:['synthetic-family'],events:[{time:freshTransport,text:'合成当前入柜'}],pickup_attention:{kind:'retained',label:'丰巢滞留中'},pickup_attention_sources:[{provider:'fengchao',status_text:'滞留中'}]});
  const homeMissing=sampleParcel({id:'synthetic-no-code',status:'pending',location:'合成西门驿站',pickup_code:'',events:[{text:'合成未知时间待领取'}]});
  homeView.context.state.parcels=[homeCurrent,{...homeCurrent},homeMissing,historicalPending,sampleParcel({id:'synthetic-transit',status:'in_transit',pickup_code:'MUST-NOT-SHOW'}),sampleParcel({id:'synthetic-manual',status:'pending',manual_collected:true,pickup_code:'MUST-NOT-SHOW'})];
  let homeModel=L.pickupHomeModel(homeView.context.state.parcels);
  check(()=>assert.equal(homeModel.current.length,2));check(()=>assert.equal(homeModel.withCode.length,1));check(()=>assert.equal(homeModel.missingCode.length,1));check(()=>assert.equal(homeModel.historical.length,1));
  check(()=>assert.equal(L.pickupHomeModel(homeView.context.state.parcels,{phoneId:'synthetic-family'}).visible.length,1));
  check(()=>assert.equal(L.pickupHomeModel(homeView.context.state.parcels,{place:'合成西门驿站'}).visible[0].id,'synthetic-no-code'));
  const absentHome=L.pickupHomeModel([{...homeCurrent,id:'synthetic-absent-code',absent:true}]);
  check(()=>assert.equal(absentHome.current.length,0));check(()=>assert.equal(absentHome.missingCode.length,0));check(()=>assert.equal(absentHome.withCode.length,0));
  const absentAll={...homeMissing,id:'synthetic-all-sources-absent',absent:true,sources:[{provider:'cainiao',absent:true},{provider:'fengchao',absent:true}]};
  const presentMerged={...homeMissing,id:'synthetic-one-present-source',absent:false,sources:[{provider:'cainiao',absent:true},{provider:'fengchao',absent:false}]};
  const oldAbsent={...historicalPending,id:'synthetic-old-absent',absent:true};
  const nativeParityRows=[absentAll,presentMerged,oldAbsent,{...homeMissing,id:'synthetic-collected-missing',status:'collected'},{...homeMissing,id:'synthetic-transit-missing',status:'in_transit'},{...homeMissing,id:'synthetic-unknown-missing',status:'unknown'},{...homeMissing,id:'synthetic-manual-missing',manual_collected:true}];
  const beforeParity=JSON.stringify(nativeParityRows),parityHome=L.pickupHomeModel(nativeParityRows);
  // Matches Android UiLogic.currentPickup: explicit pending, present,
  // not manually collected and not historical; a missing code changes no status.
  check(()=>assert.deepEqual(Array.from(parityHome.current,record=>record.id),['synthetic-one-present-source']));
  check(()=>assert.deepEqual(Array.from(parityHome.missingCode,record=>record.id),['synthetic-one-present-source']));
  check(()=>assert.deepEqual(Array.from(parityHome.historical,record=>record.id),['synthetic-all-sources-absent','synthetic-old-absent']));
  check(()=>assert.deepEqual(Array.from(L.filterParcels(nativeParityRows,{status:'all'}),record=>record.id),nativeParityRows.map(record=>record.id)));
  check(()=>assert.ok(!L.filterParcels(nativeParityRows,{status:'pending'}).some(record=>record.id===absentAll.id)));
  check(()=>assert.equal(JSON.stringify(nativeParityRows),beforeParity));
  const homeReceipt={...homeMissing,id:'synthetic-receipt-unconfirmed',pickup_action:null,recipient_phone_ids:['synthetic-family'],pickup_verification:{kind:'receipt_uncertain',label:'代收签收 · 取走待核实',message:'合成：仅有代收记录，尚无明确取走节点。',event_time:freshTransport}};
  const receiptBefore=JSON.stringify(homeReceipt),receiptModel=L.pickupHomeModel([homeReceipt,homeCurrent,homeMissing]);
  check(()=>assert.deepEqual(Array.from(receiptModel.unconfirmed,record=>record.id),[homeReceipt.id]));
  check(()=>assert.deepEqual(Array.from(receiptModel.missingCode,record=>record.id),[homeMissing.id]));
  check(()=>assert.equal(receiptModel.confirmedCount,2));check(()=>assert.equal(receiptModel.totalConfirmed,2));
  check(()=>assert.equal(receiptModel.current.length,2));check(()=>assert.equal(JSON.stringify(homeReceipt),receiptBefore));
  check(()=>assert.equal(L.pickupHomeModel([homeReceipt],{place:homeReceipt.location}).unconfirmed.length,1));
  check(()=>assert.equal(L.pickupHomeModel([homeReceipt],{phoneId:'synthetic-family'}).unconfirmed.length,1));
  check(()=>assert.equal(L.pickupHomeModel([homeReceipt],{phoneId:'synthetic-other'}).visible.length,0));
  for(const extra of [{status:'collected'},{status:'unknown'},{status:'in_transit'},{manual_collected:true},{absent:true}])check(()=>assert.equal(L.pickupHomeModel([{...homeReceipt,...extra}]).unconfirmed.length,0));
  for(const verification of [null,{kind:'future_kind',label:'合成',message:'合成'},{kind:'receipt_uncertain',label:'',message:'合成'},{kind:'receipt_uncertain',label:'合成',message:''}])check(()=>assert.equal(L.pickupHomeModel([{...homeReceipt,pickup_verification:verification}]).review.length,1));
  check(()=>assert.equal(L.pickupHomeModel([{...homeReceipt,pickup_code:'SYNTHETIC-CURRENT-CODE'}]).review.length,1));
  check(()=>assert.equal(L.pickupHomeModel([{...homeReceipt,pickup_code:'SYNTHETIC-CURRENT-CODE'}]).unconfirmed.length,0));
  check(()=>assert.equal(L.pickupHomeModel([{...homeReceipt,events:[{time:'2010-01-01 10:00',text:'合成旧代收'}]}]).historical.length,1));
  const receiptSummary=L.phoneParcelSummary({id:'synthetic-family'},[homeReceipt,homeCurrent],[]);
  check(()=>assert.equal(receiptSummary.pending,1));check(()=>assert.equal(receiptSummary.receiptUncertainPending,0));
  const receiptView=makeContext([{id:'synthetic-family',owner:'合成家人',phone:'19900000001'}]);receiptView.context.state.parcels=[homeReceipt,homeMissing];receiptView.UI.renderPickupHome();
  check(()=>assert.equal(receiptView.nodes.get('pickup-home-count').textContent,'当前待取 1 件'));
  let receiptHtml=receiptView.nodes.get('pickup-list').innerHTML;
  check(()=>assert.match(receiptHtml,/data-action="show-historical">查看收件记录 1 条/));
  check(()=>assert.doesNotMatch(receiptHtml,/unconfirmed-pickups|synthetic-receipt-unconfirmed|待取但缺码|取走状态未确认/));
  check(()=>assert.match(receiptHtml,/暂无取件码/));
  receiptView.nodes.get('pickup-list').querySelector=()=>({open:true});receiptView.UI.renderPickupHome();
  check(()=>assert.doesNotMatch(receiptView.nodes.get('pickup-list').innerHTML,/<details|synthetic-receipt-unconfirmed/));
  receiptView.context.state.parcels=[{...homeReceipt,status:'collected'}];receiptView.UI.renderPickupHome();
  check(()=>assert.doesNotMatch(receiptView.nodes.get('pickup-list').innerHTML,/show-historical|synthetic-receipt-unconfirmed/));
  check(()=>assert.equal(receiptView.calls.length,0));check(()=>assert.equal(homeReceipt.status,'pending'));
  const stoppedHistoryView=makeContext([]),stoppedHistory={...homeCurrent,id:'synthetic-stopped-history',query_suspended:true,needs_review:true,pickup_action:{kind:'records_only',label:'收件记录',reason:'旧购物查询已停用，旧码仅保留作历史参考。'},pickup_code:'01-2-003',events:[{time:'2010-01-01 10:00:00',text:'合成历史代收记录'}]};
  stoppedHistoryView.context.state.accounts=[{has_credentials:true,enabled:false}];stoppedHistoryView.context.state.parcels=[stoppedHistory];stoppedHistoryView.UI.renderPickupHome();
  check(()=>assert.match(stoppedHistoryView.nodes.get('pickup-list').innerHTML,/本次未查到明确待取/));check(()=>assert.match(stoppedHistoryView.nodes.get('pickup-list').innerHTML,/查看收件记录 1 条/));
  check(()=>assert.doesNotMatch(stoppedHistoryView.nodes.get('pickup-list').innerHTML,/show-pickup-review|01-2-003|pickup-home-card/));
  stoppedHistoryView.UI.detail(stoppedHistory.id,undefined,{autoTrace:false});
  check(()=>assert.match(stoppedHistoryView.context.modalHtml,/历史取件码/));check(()=>assert.match(stoppedHistoryView.context.modalHtml,/01-2-003/));check(()=>assert.match(stoppedHistoryView.context.modalHtml,/历史收件记录 · 暂无当前待取证据/));
  check(()=>assert.doesNotMatch(stoppedHistoryView.context.modalHtml,/等待本人领取|当前可取来源|历史待核对|pickup-retained|上次取件码 · 当前状态待核对/));
  const stoppedMissingCard=stoppedHistoryView.context.parcelCard({...stoppedHistory,pickup_code:''});
  check(()=>assert.match(stoppedMissingCard,/历史收件记录/));check(()=>assert.match(stoppedMissingCard,/暂无当前待取证据/));check(()=>assert.doesNotMatch(stoppedMissingCard,/当前无可确认|需要核对|pickup-retained|等待本人领取/));
  check(()=>assert.equal(stoppedHistory.status,'pending'));check(()=>assert.equal(stoppedHistoryView.calls.length,0));
  const manualReviewView=makeContext([]),manualReview={...homeCurrent,id:'synthetic-manual-current-conflict',status:'collected',manual_collected:true,pickup_action:{kind:'review',label:'状态需核对',reason:'本人确认已取，但当前丰巢库存仍有此件。'}};
  manualReviewView.context.state.accounts=[{has_credentials:true}];manualReviewView.context.state.parcels=[manualReview];manualReviewView.UI.renderPickupHome();
  check(()=>assert.match(manualReviewView.nodes.get('pickup-list').innerHTML,/状态待核对 1 条/));check(()=>assert.doesNotMatch(manualReviewView.nodes.get('pickup-list').innerHTML,/TEST-CURRENT-123|pickup-home-card/));
  check(()=>assert.equal(manualReviewView.nodes.get('pickup-home-count').textContent,'当前待取 0 件'));check(()=>assert.equal(manualReview.status,'collected'));check(()=>assert.equal(manualReview.manual_collected,true));
  const absentHomeCard=homeView.UI.pickupHomeCard({...homeCurrent,id:'synthetic-absent-card',absent:true},true);
  check(()=>assert.match(absentHomeCard,/暂无取件码/));check(()=>assert.doesNotMatch(absentHomeCard,/TEST-CURRENT-123/));
  homeView.UI.renderPickupHome();const newHome=homeView.nodes.get('pickup-list').innerHTML;
  check(()=>assert.equal((newHome.match(/class="pickup-home-card"|class="pickup-home-card pickup-home-missing"/g)||[]).length,2));
  check(()=>assert.match(newHome,/TEST-CURRENT-123/));check(()=>assert.doesNotMatch(newHome,/TEST-HISTORICAL|MUST-NOT-SHOW|物流时间：|来源账号查询：|合成当前入柜/));
  check(()=>assert.match(newHome,/pickup-panel pickup-retained[\s\S]*丰巢滞留中/));
  check(()=>assert.doesNotMatch(newHome,/<details|待取但缺码/));
  check(()=>assert.match(homeView.nodes.get('pickup-home-count').textContent,/当前待取 2 件/));check(()=>assert.match(newHome,/查看收件记录 1 条/));
  check(()=>assert.equal(homeView.nodes.get('historical-filter-count').textContent,1));
  homeView.nodes.get('pickup-home-place').value='合成不存在地点';homeView.UI.renderPickupHome();check(()=>assert.match(homeView.nodes.get('pickup-list').innerHTML,/本次筛选未查到明确待取/));
  homeView.nodes.get('pickup-home-place').value='';homeView.nodes.get('pickup-list').querySelector=()=>({open:true});homeView.UI.renderPickupHome();check(()=>assert.doesNotMatch(homeView.nodes.get('pickup-list').innerHTML,/<details/));
  homeView.context.state.accounts=[{has_credentials:true}];homeView.context.state.parcels=[historicalPending];homeView.UI.renderPickupHome();
  check(()=>assert.match(homeView.nodes.get('pickup-list').innerHTML,/本次未查到明确待取/));check(()=>assert.doesNotMatch(homeView.nodes.get('pickup-list').innerHTML,/TEST-HISTORICAL/));check(()=>assert.equal(homeView.nodes.get('pickup-home-count').textContent,'当前待取 0 件'));
  homeView.context.state.accounts=[];homeView.context.state.parcels=[];homeView.UI.renderPickupHome();check(()=>assert.match(homeView.nodes.get('pickup-list').innerHTML,/先连接全家的平台/));
  homeView.context.state.parcels=[homeCurrent,historicalPending];let copied=[];homeView.context.navigator={clipboard:{writeText:async text=>copied.push(text)}};
  await homeView.UI.copyPickupCode(homeCurrent.id);check(()=>assert.deepEqual(copied,['TEST-CURRENT-123']));check(()=>assert.equal(homeView.toasts.at(-1),'取件码已复制'));
  await homeView.UI.copyPickupCode(historicalPending.id);check(()=>assert.equal(copied.length,1));check(()=>assert.match(homeView.toasts.at(-1),/没有可复制/));
  homeView.context.navigator.clipboard.writeText=async()=>{throw new Error('synthetic_denied');};await homeView.UI.copyPickupCode(homeCurrent.id);check(()=>assert.match(homeView.toasts.at(-1),/未能复制/));check(()=>assert.equal(homeView.calls.length,0));
  const escapedHome=homeView.UI.pickupHomeCard({...homeCurrent,pickup_code:'<img src=x onerror="synthetic()">',owner:'<script>synthetic()</script>'});
  check(()=>assert.match(escapedHome,/&lt;img/));check(()=>assert.doesNotMatch(escapedHome,/<script>|<img/));
  const actualItemTitle='合成商品：手绘珐琅杯 / 蓝色双杯装',titledHome=homeView.UI.pickupHomeCard({...homeCurrent,title:actualItemTitle});
  check(()=>assert.match(titledHome,/class="pickup-item-title">合成商品：手绘珐琅杯 \/ 蓝色双杯装/));
  check(()=>assert.ok(titledHome.indexOf('pickup-item-title')<titledHome.indexOf('pickup-panel')));
  const missingItemHome=homeView.UI.pickupHomeCard({...homeCurrent,title:'丰巢包裹'});check(()=>assert.match(missingItemHome,/pickup-item-unknown/));check(()=>assert.match(missingItemHome,/商品信息待补充/));
  const maliciousTitleHome=homeView.UI.pickupHomeCard({...homeCurrent,title:'<img src=x onerror="synthetic()"> "合成商品"'});check(()=>assert.match(maliciousTitleHome,/&lt;img src=x onerror=&quot;synthetic\(\)&quot;&gt;/));check(()=>assert.doesNotMatch(maliciousTitleHome,/<img|onerror="synthetic/));

  const toggledModal=makeContext([]);toggledModal.context.state.accounts=[{id:'synthetic-toggle',provider:'pdd',label:'合成暂停',enabled:true,has_credentials:true,status:'partial'}];
  toggledModal.context.$=selector=>toggledModal.nodes.get(selector.slice(1));
  toggledModal.setHandler(async(_url,body)=>{toggledModal.context.state.accounts=toggledModal.context.state.accounts.map(account=>({...account,enabled:body.enabled}));return {ok:true};});
  vm.runInContext(appSource.slice(appSource.indexOf("document.addEventListener('click',async e=>"),appSource.indexOf("$('#login-form').onsubmit")),toggledModal.context);
  toggledModal.UI.manageFamilyAccount('synthetic-toggle');await toggledModal.click({action:'toggle',id:'synthetic-toggle'});
  check(()=>assert.equal(toggledModal.nodes.get('modal').open,false));check(()=>assert.equal(toggledModal.context.state.accounts[0].enabled,false));check(()=>assert.match(toggledModal.toasts.at(-1),/已暂停账号，授权继续保留/));

  const authorizationView=makeContext(Array.from({length:14},(_,index)=>({id:'synthetic-phone-'+index,owner:'合成家人'+index,phone:'19900000'+String(index).padStart(3,'0'),connections:index<5?[{account_id:'synthetic-account-'+index,provider:'fengchao',enabled:true,status:index===0?'ready':'upstream_error',last_success:'2026-10-21T00:00:00Z'}]:[]})));
  authorizationView.context.state.accounts=Array.from({length:5},(_,index)=>({id:'synthetic-account-'+index,has_credentials:true})).concat([{id:'unmapped-synthetic',has_credentials:true,status:'ready',phone:''}]);
  authorizationView.UI.renderPhones();const summary=authorizationView.nodes.get('phone-list').innerHTML;
  check(()=>assert.match(authorizationView.nodes.get('family-fc-summary').textContent,/丰巢已授权 5 \/ 14 · 待登录 9/));
  check(()=>assert.equal((summary.match(/>异常<\/span>/g)||[]).length,4));
  check(()=>assert.equal((summary.match(/data-action="phone-connect"/g)||[]).length,9));
  check(()=>assert.equal(authorizationView.nodes.get('connect-family').textContent,'继续验证剩余 9 个'));
  check(()=>assert.equal(authorizationView.calls.length,0));
  await authorizationView.UI.startFamilySms();
  check(()=>assert.equal(authorizationView.nodes.get('family-sms-phone').value,'19900000005'));
  check(()=>assert.match(authorizationView.context.modalHtml,/先前已授权 5 个/));
  check(()=>assert.equal(authorizationView.calls.length,1));check(()=>assert.equal(authorizationView.calls[0].url,'/api/dashboard'));
  authorizationView.nodes.get('family-sms-code').value='123456';const unchangedModal=authorizationView.context.modalHtml;authorizationView.UI.renderPhones();
  check(()=>{assert.equal(authorizationView.context.modalHtml,unchangedModal);assert.equal(authorizationView.nodes.get('family-sms-code').value,'123456');});
  const allAuthorized=makeContext([{id:'all',owner:'合成家人',phone:'19900000001',connections:[{account_id:'synthetic',provider:'fengchao',status:'connected',enabled:true,has_credentials:true}]}]);allAuthorized.UI.renderPhones();
  check(()=>assert.equal(allAuthorized.nodes.get('connect-family').disabled,true));
  check(()=>assert.equal(allAuthorized.nodes.get('connect-family').textContent,'全部号码已授权'));
  check(()=>assert.doesNotMatch(allAuthorized.nodes.get('phone-list').innerHTML,/data-action="phone-connect"/));
  const explicitFalse=makeContext([{id:'false',owner:'合成家人',phone:'19900000001',connections:[{account_id:'synthetic',provider:'fengchao',status:'ready',enabled:true,has_credentials:false,last_success:'2026-10-21T00:00:00Z'}]}]);
  explicitFalse.context.state.accounts=[{id:'synthetic',has_credentials:true}];explicitFalse.UI.renderPhones();
  check(()=>assert.match(explicitFalse.nodes.get('family-fc-summary').textContent,/丰巢已授权 0 \/ 1/));

  const historical=makeContext([]),eventTime='2026-08-17T03:04:05Z',queryTime='2026-10-22T04:05:06Z';
  const historicalParcel=sampleParcel({sources:[{provider:'jd',label:'合成京东',seen_at:queryTime}],seen_at:queryTime,updated_at:queryTime,
    events:[{time:eventTime,text:'合成八月历史运输',sources:[{provider:'jd',label:'合成京东'}]}],
    order_events:[{time:'2026-08-16T01:02:03Z',text:'合成历史下单'}]});
  const historicalCard=historical.context.parcelCard(historicalParcel);
  check(()=>assert.match(historicalCard,/合成八月历史运输<\/div>\s*<div class="card-times"><div class="event-time">物流时间：<time>2026-08-17 11:04:05（北京时间）<\/time>/));
  check(()=>assert.match(historicalCard,/<div class="query-time">来源账号查询：<time>2026-10-22 12:05:06（北京时间）<\/time>/));
  check(()=>assert.doesNotMatch(historicalCard,/查询于/));
  const noEventTime=historical.context.parcelCard({...historicalParcel,events:[{text:'合成无时间运输',updated_at:queryTime}]});
  check(()=>assert.match(noEventTime,/物流时间：<time>平台未提供<\/time>/));
  check(()=>assert.equal((noEventTime.match(/2026-10-22 12:05:06/g)||[]).length,1));
  const noEvents=historical.context.parcelCard({...historicalParcel,events:[],status_raw:'合成状态快照'});
  check(()=>assert.match(noEvents,/合成状态快照<\/div>\s*<div class="card-times"><div class="event-time">物流时间：<time>平台未提供<\/time>/));
  const maliciousTime='<img src=x onerror="synthetic()">';
  const escapedCard=historical.context.parcelCard({...historicalParcel,events:[{time:maliciousTime,text:'合成异常来源时间'}]});
  check(()=>{assert.match(escapedCard,/&lt;img src=x onerror=&quot;synthetic\(\)&quot;&gt;（来源原文）/);assert.doesNotMatch(escapedCard,/<img src=x/);});
  historical.context.state.parcels=[historicalParcel];historical.UI.detail('parcel-1');
  check(()=>assert.match(historical.context.modalHtml,/物流时间：<time>2026-08-17 11:04:05（北京时间）<\/time>/));
  check(()=>assert.match(historical.context.modalHtml,/class="query-time">来源账号查询：2026-10-22 12:05:06（北京时间）/));
  check(()=>assert.match(historical.context.modalHtml,/订单流程时间：<time>2026-08-16 09:02:03（北京时间）<\/time>/));
  const missingDetail=makeContext([]);missingDetail.context.state.parcels=[{...historicalParcel,events:[{text:'合成无时间运输',seen_at:queryTime,time:maliciousTime}]}];missingDetail.UI.detail('parcel-1');
  check(()=>{assert.match(missingDetail.context.modalHtml,/&lt;img src=x/);assert.doesNotMatch(missingDetail.context.modalHtml,/<img src=x/);});
  check(()=>assert.match(missingDetail.context.modalHtml,/按来源顺序展示 · 部分节点时间未完整提供/));
  check(()=>assert.doesNotMatch(missingDetail.context.modalHtml,/按物流时间倒序|最新事件在上/));
  check(()=>assert.match(historical.context.modalHtml,/按物流时间倒序/));
  const orderView=makeContext([]),order={...historicalParcel,id:'synthetic-order',record_kind:'order',tracking_number:'',order_id:'SYNTHETIC-ORDER'};
  orderView.context.state.orders=[order];orderView.UI.renderOrders();const orderHtml=orderView.nodes.get('parcel-list').innerHTML;
  check(()=>assert.match(orderHtml,/合成历史下单<\/p><div class="event-time">订单流程时间：<time>2026-08-16 09:02:03（北京时间）<\/time>/));
  check(()=>assert.match(orderHtml,/来源账号查询：<time>2026-10-22 12:05:06（北京时间）<\/time>/));
  check(()=>assert.doesNotMatch(orderHtml,/合成八月历史运输/));
  orderView.context.state.orders=[{...order,order_events:[{text:'合成缺时订单',updated_at:queryTime}],updated_at:queryTime}];orderView.UI.renderOrders();
  check(()=>assert.match(orderView.nodes.get('parcel-list').innerHTML,/订单流程时间：<time>平台未提供<\/time>/));
  orderView.UI.detail('synthetic-order');
  check(()=>assert.match(orderView.context.modalHtml,/订单流程时间：<time>平台未提供<\/time>/));
  check(()=>assert.equal(orderView.calls.length,0));

  const phones=[{id:'p1',owner:'合成甲',phone:'19900000001',connections:[]},{id:'p2',owner:'合成乙',phone:'18811110001',connections:[]}];
  const sms=makeContext(phones);let rejectCode=true;
  sms.setHandler(async(url)=>{
    if(url==='/api/accounts')return {id:'synthetic-account',enabled:true};
    if(url.startsWith('/api/accounts/')&&url.endsWith('/sms'))return {status:'code_sent',challenge_id:'synthetic-challenge'};
    if(url.startsWith('/api/auth/')){if(rejectCode)throw new Error('合成验证码错误');return {ok:true};}
    throw new Error('Unexpected synthetic API');
  });
  await sms.UI.startFamilySms();check(()=>assert.equal(sms.calls.length,1));check(()=>assert.equal(sms.calls[0].url,'/api/dashboard'));
  check(()=>assert.equal(sms.nodes.get('family-sms-phone').value,'19900000001'));
  await sms.nodes.get('family-sms-phone-form').onsubmit({preventDefault(){}});
  check(()=>assert.equal(sms.calls.filter(c=>c.url==='/api/accounts').length,1));
  const smsCalls=()=>sms.calls.filter(c=>c.url.startsWith('/api/accounts/')&&c.url.endsWith('/sms')).length;
  check(()=>assert.equal(smsCalls(),1));
  await sms.nodes.get('family-sms-phone-form').onsubmit({preventDefault(){}});check(()=>assert.equal(smsCalls(),1));
  sms.nodes.get('family-sms-code').value='123456';await sms.nodes.get('family-sms-code-form').onsubmit({preventDefault(){}});
  check(()=>assert.equal(sms.nodes.get('family-sms-code').value,''));
  check(()=>assert.equal(sms.nodes.get('family-sms-next').classList.contains('hidden'),true));
  check(()=>assert.match(sms.nodes.get('family-sms-error').textContent,/合成验证码错误/));
  rejectCode=false;sms.nodes.get('family-sms-code').value='654321';await sms.nodes.get('family-sms-code-form').onsubmit({preventDefault(){}});
  check(()=>assert.equal(sms.nodes.get('family-sms-next').classList.contains('hidden'),false));check(()=>assert.equal(smsCalls(),1));
  check(()=>assert.equal(sms.nodes.get('wizard-current-state').textContent,'已授权 · 等待查询'));
  check(()=>assert.match(sms.nodes.get('wizard-progress-summary').textContent,/本轮已授权 1 个 · 尚余 1 个待处理/));
  check(()=>assert.match(sms.nodes.get('family-fc-summary').textContent,/丰巢已授权 1 \/ 2/));
  check(()=>assert.equal(sms.context.state.phones[0].connections[0].has_credentials,true));
  check(()=>assert.equal(sms.context.state.phones[0].connections[0].account_id,'synthetic-account'));
  sms.nodes.get('family-sms-next').onclick();check(()=>assert.equal(sms.nodes.get('family-sms-phone').value,'18811110001'));check(()=>assert.equal(smsCalls(),1));

  const reused=makeContext([{id:'p1',owner:'合成甲',phone:'19900000001',connections:[{account_id:'reuse-id',provider:'fengchao',status:'not_connected',enabled:true}]}]);
  reused.setHandler(async()=>({status:'code_sent',challenge_id:'synthetic-challenge'}));await reused.UI.startFamilySms();
  await reused.nodes.get('family-sms-phone-form').onsubmit({preventDefault(){}});
  check(()=>assert.equal(reused.calls.length,2));check(()=>assert.equal(reused.calls[1].url,'/api/accounts/reuse-id/sms'));

  const canceled=makeContext(phones);let resolveCreate;canceled.setHandler(url=>url==='/api/dashboard'?Promise.resolve({}):new Promise(resolve=>{resolveCreate=resolve;}));
  await canceled.UI.startFamilySms();const pending=canceled.nodes.get('family-sms-phone-form').onsubmit({preventDefault(){}});
  canceled.context.closeModal();resolveCreate({id:'created-after-close'});await pending;check(()=>assert.equal(canceled.calls.length,2));

  const single=makeContext([{id:'single-phone',owner:'合成单号',phone:'19900000003',connections:[{account_id:'single-account',provider:'fengchao',status:'not_connected',enabled:true,has_credentials:false}]}]);let navigated='';
  single.context.navigate=view=>{navigated=view;};single.setHandler(async url=>url.endsWith('/sms')&&url.startsWith('/api/accounts/')?{status:'code_sent',challenge_id:'single-challenge'}:{ok:true});
  single.UI.smsLogin({id:'single-account',provider:'fengchao',owner:'合成单号',phone:'19900000003',enabled:true});
  await single.nodes.get('family-sms-phone-form').onsubmit({preventDefault(){}});single.nodes.get('family-sms-code').value='123456';await single.nodes.get('family-sms-code-form').onsubmit({preventDefault(){}});
  single.nodes.get('family-sms-next').onclick();
  check(()=>assert.equal(navigated,''));check(()=>assert.equal(single.nodes.get('modal').open,false));
  check(()=>assert.match(single.nodes.get('family-fc-summary').textContent,/丰巢已授权 1 \/ 1/));check(()=>assert.equal(single.calls.filter(call=>call.url!=='/api/dashboard').length,2));check(()=>assert.equal(single.calls.filter(call=>call.url==='/api/dashboard').length,1));

  const trace=makeContext([]),old=sampleParcel(),orderSentinel=[{id:'order-only',record_kind:'order'}];
  trace.context.state.parcels=[old];trace.context.state.orders=orderSentinel;
  trace.setHandler(async()=>({parcel:{...old,events:[...old.events,{time:'2026-10-21 11:00',text:'合成到站'}]},cached:false,warnings:[],message:'合成补查完成'}));
  check(()=>assert.equal(trace.calls.length,0));
  trace.UI.detail('parcel-1');
  check(()=>assert.match(trace.context.modalHtml,/合成运输/));
  check(()=>assert.equal(trace.calls.length,0));
  await trace.flushTimers();
  check(()=>assert.equal(trace.calls.length,0));await trace.nodes.get('trace-parcel').onclick();
  check(()=>assert.equal(trace.calls.length,1));check(()=>assert.equal(trace.context.state.parcels[0].events.length,2));
  check(()=>assert.equal(trace.context.state.orders,orderSentinel));
  check(()=>assert.equal(trace.timerCount(),0));await trace.flushTimers();check(()=>assert.equal(trace.calls.length,1));
  trace.setHandler(async()=>{throw new Error('合成补查不可用');});
  const previous=trace.context.state.parcels[0];await trace.nodes.get('trace-parcel').onclick();
  check(()=>assert.equal(trace.context.state.parcels[0],previous));check(()=>assert.match(trace.nodes.get('trace-error').textContent,/原有时间线继续保留/));

  for(const status of [429,409]){
    const limited=makeContext([]),original=sampleParcel();limited.context.state.parcels=[original];
    limited.setHandler(async()=>{const error=new Error('合成服务端限流或忙碌');error.status=status;throw error;});
    limited.UI.detail('parcel-1');await limited.nodes.get('trace-parcel').onclick();
    check(()=>assert.equal(limited.context.state.parcels[0],original));
    check(()=>assert.match(limited.nodes.get('trace-error').textContent,/稍后可手动补查/));
    check(()=>assert.equal(limited.nodes.get('trace-parcel').disabled,false));
    await limited.flushTimers();check(()=>assert.equal(limited.calls.length,1));
  }

  const closedBefore=makeContext([]);closedBefore.context.state.parcels=[sampleParcel()];closedBefore.UI.detail('parcel-1');
  closedBefore.context.closeModal();await closedBefore.flushTimers();check(()=>assert.equal(closedBefore.calls.length,0));

  const scopedDetail=makeContext([]);scopedDetail.context.state.parcels=[sampleParcel({events:scopedEvents})];scopedDetail.UI.detail('parcel-1',undefined,{autoTrace:false});
  check(()=>assert.match(scopedDetail.context.modalHtml,/其他入柜批次 · 不参与当前取件状态/));
  check(()=>assert.match(scopedDetail.context.modalHtml,/<p>合成其他入柜批次已取走<\/p>/));
  check(()=>assert.match(scopedDetail.context.modalHtml,/<p>合成快递员已取件<\/p>/));
  const closeListener=appSource.match(/\$\('#modal'\)\.addEventListener\('close',(\(\)=>\{.*?\})\);/)[1];
  scopedDetail.context.$=selector=>scopedDetail.nodes.get(selector.slice(1));vm.runInContext('window.syntheticCloseListener='+closeListener,scopedDetail.context);
  const newViewCleanup=scopedDetail.context.modalCleanup;scopedDetail.context.syntheticCloseListener();
  check(()=>assert.equal(scopedDetail.context.modalCleanup,newViewCleanup));
  scopedDetail.context.state.parcels=[sampleParcel({events:scopedEvents,title:'合成新窗口仍可更新'})];check(()=>assert.equal(scopedDetail.UI.refreshOpenDetail(),true));
  scopedDetail.nodes.get('modal').open=false;scopedDetail.context.syntheticCloseListener();check(()=>assert.equal(scopedDetail.context.modalCleanup,null));
  scopedDetail.nodes.get('modal').open=true;scopedDetail.context.state.parcels=[sampleParcel({title:'合成关闭后不再更新'})];check(()=>assert.equal(scopedDetail.UI.refreshOpenDetail(),false));

  const late=makeContext([]),lateOriginal=sampleParcel();late.context.state.parcels=[lateOriginal];let resolveTrace;
  late.setHandler(()=>new Promise(resolve=>{resolveTrace=resolve;}));late.UI.detail('parcel-1');
  await late.flushTimers();check(()=>assert.equal(late.calls.length,0));
  const inFlight=late.nodes.get('trace-parcel').onclick();late.context.closeModal();resolveTrace({parcel:{...lateOriginal,events:[]},message:'合成迟到结果'});await inFlight;
  check(()=>assert.equal(late.context.state.parcels[0],lateOriginal));check(()=>assert.equal(late.nodes.get('modal').open,false));

  const manualRace=makeContext([]),raceRecord=sampleParcel();manualRace.context.state.parcels=[raceRecord];
  manualRace.setHandler(async()=>({parcel:raceRecord,cached:true,warnings:[],message:'合成缓存'}));manualRace.UI.detail('parcel-1');
  await manualRace.nodes.get('trace-parcel').onclick();await manualRace.flushTimers();check(()=>assert.equal(manualRace.calls.length,1));

  const bodyRefresh=makeContext([]),bodyBefore=sampleParcel({phone:'19900000001',phone_full:'19900000001',phone_display_kind:'recipient'});bodyRefresh.context.state.parcels=[bodyBefore];
  bodyRefresh.UI.detail(bodyBefore.id,undefined,{autoTrace:false});const originalDetailCleanup=bodyRefresh.context.modalCleanup,body=bodyRefresh.nodes.get('modal-content');
  body.scrollTop=246;body.detailSections.find(section=>section.dataset.detailKey==='order-flow').open=true;bodyRefresh.UI.togglePhoneVisibility();
  const bodyAfter={...bodyBefore,status:'collected',pickup_code:'',collected_at:'2026-10-24 20:20:20',status_raw:'合成本人已取走',events:[{time:'2026-10-24 20:20:20',text:'合成本人已取走'},...bodyBefore.events]};bodyRefresh.context.state.parcels=[bodyAfter];
  check(()=>assert.equal(bodyRefresh.UI.refreshOpenDetail(),true));check(()=>assert.match(bodyRefresh.context.modalHtml,/data-state="collected"/));
  check(()=>assert.doesNotMatch(bodyRefresh.context.modalHtml.split('<div class="timeline-heading">')[0],/class="detail-pickup-panel/));
  check(()=>assert.match(bodyRefresh.context.modalHtml,/合成本人已取走/));check(()=>assert.match(bodyRefresh.context.modalHtml,/合成运输/));
  check(()=>assert.equal(body.scrollTop,246));check(()=>assert.equal(body.detailSections.find(section=>section.dataset.detailKey==='order-flow').open,true));
  check(()=>assert.equal(bodyRefresh.UI.phonesVisible(),false));check(()=>assert.equal(bodyRefresh.context.modalCleanup,originalDetailCleanup));check(()=>assert.equal(bodyRefresh.nodes.get('modal').open,true));
  check(()=>assert.equal(bodyRefresh.calls.length,0));check(()=>assert.equal(bodyRefresh.timerCount(),0));check(()=>assert.equal(bodyRefresh.UI.refreshOpenDetail(),false));
  bodyRefresh.context.state.parcels=[];bodyRefresh.UI.refreshOpenDetail();check(()=>assert.match(bodyRefresh.nodes.get('detail-record-notice').textContent,/暂未返回.*不表示已经取走/));check(()=>assert.equal(bodyRefresh.nodes.get('modal').open,true));
  bodyRefresh.context.modal('合成官方验证','<input id="synthetic-unsent-code" value="SYNTHETIC_UNSENT">');const loginBody=bodyRefresh.context.modalHtml;bodyRefresh.context.state.parcels=[bodyAfter];
  check(()=>assert.equal(bodyRefresh.UI.refreshOpenDetail(),false));check(()=>assert.equal(bodyRefresh.context.modalHtml,loginBody));check(()=>assert.equal(bodyRefresh.nodes.get('synthetic-unsent-code').value,'SYNTHETIC_UNSENT'));check(()=>assert.equal(bodyRefresh.calls.length,0));

  const lateList=makeContext([]),traceBefore=sampleParcel();lateList.context.state.parcels=[traceBefore];let lateTraceReply;
  lateList.setHandler(()=>new Promise(resolve=>{lateTraceReply=resolve;}));lateList.UI.detail(traceBefore.id,undefined,{autoTrace:false});const tracePending=lateList.nodes.get('trace-parcel').onclick();
  const listCollected={...traceBefore,status:'collected',pickup_code:'',collected_at:'2026-10-24 21:00:00',events:[{time:'2026-10-24 21:00:00',text:'合成新清单本人已取走'}]};lateList.context.state.parcels=[listCollected];
  check(()=>assert.equal(lateList.UI.refreshOpenDetail(),false));lateTraceReply({parcel:traceBefore,message:'合成较晚到达的旧补查'});await tracePending;
  check(()=>assert.equal(lateList.context.state.parcels[0],listCollected));check(()=>assert.match(lateList.context.modalHtml,/data-state="collected"/));check(()=>assert.match(lateList.context.modalHtml,/保留较新的清单状态/));check(()=>assert.equal(lateList.calls.length,1));check(()=>assert.equal(lateList.timerCount(),0));

  const snapshotGuard=makeContext([]);let snapshotRenders=0;snapshotGuard.context.render=()=>{snapshotRenders++;snapshotGuard.UI.refreshOpenDetail();};
  vm.runInContext(appSource.slice(appSource.indexOf('let dashboardSequence='),appSource.indexOf('function render(){')),snapshotGuard.context);
  const snapshotAt=(time,title,refresh)=>({accounts:[],phones:[],parcels:[{id:'synthetic-snapshot',title}],orders:[],generated_at:time,refresh});
  check(()=>assert.equal(snapshotGuard.context.applyDashboardSnapshot(snapshotAt('2026-10-24T10:00:01Z','合成较新清单')),true));
  check(()=>assert.equal(snapshotGuard.context.applyDashboardSnapshot(snapshotAt('2026-10-24T10:00:00Z','合成较旧清单')),false));check(()=>assert.equal(snapshotGuard.context.state.parcels[0].title,'合成较新清单'));
  check(()=>assert.equal(snapshotGuard.context.applyDashboardSnapshot(snapshotAt('2026-10-24T10:00:01Z','合成同秒新结果')),true));check(()=>assert.equal(snapshotGuard.context.state.parcels[0].title,'合成同秒新结果'));
  snapshotGuard.context.applyDashboardSnapshot(snapshotAt('2026-10-24T10:00:02Z','合成任务完成',{id:'synthetic-job',state:'completed',total:2,completed:2}));
  snapshotGuard.context.applyDashboardSnapshot(snapshotAt('2026-10-24T10:00:03Z','合成包裹仍可更新',{id:'synthetic-job',state:'running',total:2,completed:1}));
  check(()=>assert.equal(snapshotGuard.context.state.refresh.state,'completed'));check(()=>assert.equal(snapshotGuard.context.state.refresh.completed,2));check(()=>assert.equal(snapshotGuard.context.state.parcels[0].title,'合成包裹仍可更新'));
  snapshotGuard.context.applyDashboardSnapshot(snapshotAt('2026-10-24T10:00:04Z','合成下一任务',{id:'synthetic-next-job',state:'queued'}));check(()=>assert.equal(snapshotGuard.context.state.refresh.state,'queued'));check(()=>assert.equal(snapshotGuard.context.state.refresh.id,'synthetic-next-job'));
  const reverseSnapshot=makeContext([]);let resolveFirst,resolveSecond;reverseSnapshot.context.render=()=>{};vm.runInContext(appSource.slice(appSource.indexOf('let dashboardSequence='),appSource.indexOf('function render(){')),reverseSnapshot.context);
  reverseSnapshot.setHandler(()=>new Promise(resolve=>{if(!resolveFirst)resolveFirst=resolve;else resolveSecond=resolve;}));const firstLoad=reverseSnapshot.context.load(),secondLoad=reverseSnapshot.context.load();
  resolveSecond(snapshotAt(undefined,'合成后发先回'));await secondLoad;resolveFirst(snapshotAt(undefined,'合成先发后回'));const rejectedFirst=await firstLoad;check(()=>assert.equal(rejectedFirst,false));check(()=>assert.equal(reverseSnapshot.context.state.parcels[0].title,'合成后发先回'));check(()=>assert.equal(reverseSnapshot.calls.length,2));

  const backgroundPoll=makeContext([]);backgroundPoll.context.$=selector=>backgroundPoll.nodes.get(selector.slice(1));backgroundPoll.context.render=()=>{};
  vm.runInContext(appSource.slice(appSource.indexOf('let dashboardSequence='),appSource.indexOf('function render(){')),backgroundPoll.context);
  backgroundPoll.nodes.get('application').classList.remove('hidden');backgroundPoll.context.document.hidden=true;backgroundPoll.context.document.visibilityState='hidden';
  check(()=>assert.equal(typeof backgroundPoll.context.pollDashboardInBackground,'function'));
  check(()=>assert.equal(backgroundPoll.calls.length,0));
  const hiddenPollResult=await backgroundPoll.context.pollDashboardInBackground();check(()=>assert.equal(hiddenPollResult,false));check(()=>assert.equal(backgroundPoll.calls.length,0));
  backgroundPoll.context.document.hidden=false;backgroundPoll.context.document.visibilityState='visible';backgroundPoll.nodes.get('application').classList.add('hidden');
  const loggedOutPoll=await backgroundPoll.context.pollDashboardInBackground();check(()=>assert.equal(loggedOutPoll,false));check(()=>assert.equal(backgroundPoll.calls.length,0));backgroundPoll.nodes.get('application').classList.remove('hidden');
  let backgroundReply,manualReply;backgroundPoll.setHandler(()=>new Promise(resolve=>{if(!backgroundReply)backgroundReply=resolve;else manualReply=resolve;}));
  const pendingBackground=backgroundPoll.context.pollDashboardInBackground();const overlapBackground=await backgroundPoll.context.pollDashboardInBackground();
  check(()=>assert.equal(overlapBackground,false));check(()=>assert.equal(backgroundPoll.calls.length,1));
  const manualDuringBackground=backgroundPoll.context.load();check(()=>assert.equal(backgroundPoll.calls.length,2));
  manualReply(snapshotAt('2026-10-24T10:00:02Z','合成手动查询后的新清单',{id:'synthetic-background-job',state:'completed',total:1,completed:1}));await manualDuringBackground;
  backgroundReply(snapshotAt('2026-10-24T10:00:01Z','合成较旧后台清单',{id:'synthetic-background-job',state:'running',total:1,completed:0}));await pendingBackground;
  check(()=>assert.equal(backgroundPoll.context.state.parcels[0].title,'合成手动查询后的新清单'));check(()=>assert.equal(backgroundPoll.context.state.refresh.state,'completed'));
  backgroundPoll.setHandler(async()=>{throw new Error('synthetic-background-read-failed');});const failedBackground=await backgroundPoll.context.pollDashboardInBackground();check(()=>assert.equal(failedBackground,false));
  backgroundPoll.setHandler(async()=>snapshotAt('2026-10-24T10:00:03Z','合成异常后下一轮仍可读取'));const recoveredBackground=await backgroundPoll.context.pollDashboardInBackground();check(()=>assert.equal(recoveredBackground,true));check(()=>assert.equal(backgroundPoll.context.state.parcels[0].title,'合成异常后下一轮仍可读取'));
  let visibilityHandler,intervalHandler;backgroundPoll.context.document.addEventListener=(type,handler)=>{if(type==='visibilitychange')visibilityHandler=handler;};backgroundPoll.context.setInterval=(handler,delay)=>{intervalHandler=handler;check(()=>assert.equal(delay,5000));};
  vm.runInContext(appSource.slice(appSource.indexOf('setInterval(pollDashboardInBackground'),appSource.indexOf('// Both deferred scripts')),backgroundPoll.context);
  check(()=>assert.equal(intervalHandler,backgroundPoll.context.pollDashboardInBackground));check(()=>assert.equal(visibilityHandler,backgroundPoll.context.pollDashboardInBackground));
  backgroundPoll.context.document.hidden=true;backgroundPoll.context.document.visibilityState='hidden';let visibilityReply;backgroundPoll.setHandler(()=>new Promise(resolve=>{visibilityReply=resolve;}));
  const callsBeforeVisibility=backgroundPoll.calls.length;await visibilityHandler();check(()=>assert.equal(backgroundPoll.calls.length,callsBeforeVisibility));
  backgroundPoll.context.document.hidden=false;backgroundPoll.context.document.visibilityState='visible';backgroundPoll.nodes.get('modal').open=true;const heldInput={value:'synthetic-unsent-verification'};backgroundPoll.context.document.activeElement=heldInput;
  const visibleResume=visibilityHandler();await visibilityHandler();check(()=>assert.equal(backgroundPoll.calls.length,callsBeforeVisibility+1));
  visibilityReply(snapshotAt('2026-10-24T10:00:04Z','合成回到前台的一次新清单'));await visibleResume;
  check(()=>assert.equal(backgroundPoll.nodes.get('modal').open,true));check(()=>assert.equal(backgroundPoll.context.document.activeElement,heldInput));check(()=>assert.equal(heldInput.value,'synthetic-unsent-verification'));
  check(()=>assert.ok(backgroundPoll.calls.every(call=>call.url==='/api/dashboard'&&call.body===undefined&&call.method===undefined)));

  const noCainiao=makeContext([]);noCainiao.context.state.parcels=[sampleParcel({sources:[{provider:'fengchao',label:'合成丰巢'}]})];
  noCainiao.UI.detail('parcel-1');await noCainiao.flushTimers();check(()=>assert.equal(noCainiao.calls.length,0));
  const onlyOrder=makeContext([]);onlyOrder.context.state.orders=[sampleParcel({record_kind:'order'})];
  onlyOrder.UI.detail('parcel-1');await onlyOrder.flushTimers();check(()=>assert.equal(onlyOrder.calls.length,0));

  const pddOrder=makeContext([]);pddOrder.context.state.orders=[{id:'synthetic-pdd-order',record_kind:'order',title:'',order_id:'SYNTHETIC-PDD-ORDER',sources:[{provider:'pdd',label:'合成拼多多'}],order_events:[]}];
  pddOrder.UI.renderOrders();
  check(()=>assert.match(pddOrder.nodes.get('parcel-list').innerHTML,/<span class="pill pdd">拼多多<\/span>/));
  check(()=>assert.doesNotMatch(pddOrder.nodes.get('parcel-list').innerHTML,/京东/));
  pddOrder.UI.detail('synthetic-pdd-order');check(()=>assert.match(pddOrder.context.modalHtml,/来源平台尚未返回真实运单号/));

  const startResult={challenge_id:'synthetic-browser-challenge',status:'pending',viewport:{width:390,height:844},image_url:'/api/browser-auth/synthetic-browser-challenge/frame.png'};
  const browser=makeContext([]);browser.context.state.accounts=[{id:'pdd-account',provider:'pdd'}];
  browser.setHandler(async(url)=>url.endsWith('/browser')?startResult:url.endsWith('/poll')?{status:'pending'}:{ok:true});
  vm.runInContext(appSource.slice(appSource.indexOf('async function connect('),appSource.indexOf('function smsLogin(')),browser.context);
  await browser.context.connect('pdd-account');
  check(()=>assert.equal(browser.calls.length,1));check(()=>assert.equal(browser.calls[0].url,'/api/accounts/pdd-account/browser'));
  check(()=>assert.equal(browser.frameCalls.length,1));check(()=>assert.match(browser.frameCalls[0].url,/^\/api\/browser-auth\/synthetic-browser-challenge\/frame\.png$/));
  check(()=>assert.doesNotMatch(browser.context.modalHtml,/手机淘宝|导入会话|Cookie/));
  check(()=>assert.match(browser.context.modalHtml,/由你点击官方按钮获取验证码/));
  check(()=>assert.match(browser.context.modalHtml,/会话期限由拼多多决定/));
  const image=browser.nodes.get('browser-login-frame');
  image.onpointerdown({pointerId:1,clientX:107.5,clientY:231,button:0});
  await image.onpointerup({pointerId:1,clientX:107.5,clientY:231});
  check(()=>assert.deepEqual(JSON.parse(JSON.stringify(browser.calls.at(-1).body)),{kind:'click',x:195,y:422}));
  check(()=>assert.equal(browser.frameCalls.length,2));check(()=>assert.deepEqual(browser.revoked,['blob:synthetic-1']));
  const beforeSwipe=browser.calls.length;
  image.onpointerdown({pointerId:2,clientX:20,clientY:100,button:0});await image.onpointerup({pointerId:2,clientX:150,clientY:100});
  check(()=>assert.equal(browser.calls.length,beforeSwipe));
  browser.nodes.get('browser-drag-mode').onclick();
  image.onpointerdown({pointerId:3,clientX:20,clientY:100,button:0});await image.onpointerup({pointerId:3,clientX:150,clientY:100});
  check(()=>assert.deepEqual(JSON.parse(JSON.stringify(browser.calls.at(-1).body)),{kind:'drag',from:{x:20,y:160},to:{x:280,y:160}}));
  browser.nodes.get('browser-input-text').value='19900000000';
  check(()=>assert.equal(browser.calls.filter(c=>c.body?.kind==='type').length,0));
  await browser.nodes.get('browser-text-form').onsubmit({preventDefault(){}});
  check(()=>assert.deepEqual(JSON.parse(JSON.stringify(browser.calls.at(-1).body)),{kind:'type',text:'19900000000'}));
  check(()=>assert.equal(browser.nodes.get('browser-input-text').value,''));
  browser.nodes.get('browser-input-text').value='A'.repeat(257);const beforeLong=browser.calls.length;
  await browser.nodes.get('browser-text-form').onsubmit({preventDefault(){}});check(()=>assert.equal(browser.calls.length,beforeLong));
  await browser.nodes.get('browser-key-enter').onclick();check(()=>assert.deepEqual(JSON.parse(JSON.stringify(browser.calls.at(-1).body)),{kind:'key',key:'Enter'}));
  const beforeKeyboard=browser.calls.length;image.onkeydown({key:'Tab',preventDefault(){throw new Error('Local Tab navigation must remain available');}});
  image.onkeydown({key:'Backspace',ctrlKey:true,preventDefault(){throw new Error('Modifier shortcuts must not be forwarded');}});
  check(()=>assert.equal(browser.calls.length,beforeKeyboard));
  const beforeRefresh=browser.frameCalls.length;await browser.nodes.get('browser-refresh-frame').onclick();
  check(()=>assert.equal(browser.frameCalls.length,beforeRefresh)); // Rapid refreshes are throttled.
  browser.nodes.get('browser-input-text').value='SYNTHETIC_OTP_NOT_RETAINED';browser.context.closeModal();
  check(()=>assert.equal(browser.nodes.get('browser-input-text').value,''));check(()=>assert.equal(browser.timerCount(),0));
  check(()=>assert.equal(browser.calls.filter(c=>/\/sms$|\/qr$/.test(c.url)).length,0));

  const accountCards=makeContext([]);accountCards.context.state.accounts=[{id:'pdd-a',provider:'pdd',label:'合成拼多多',enabled:true,has_credentials:false},{id:'jd-a',provider:'jd',label:'合成京东',enabled:true,has_credentials:true}];
  accountCards.context.$=selector=>accountCards.nodes.get(selector.slice(1));accountCards.context.healthText=()=>'';
  vm.runInContext(appSource.slice(appSource.indexOf('function renderAccounts('),appSource.indexOf('function renderPhones(')),accountCards.context);accountCards.context.renderAccounts();
  check(()=>assert.doesNotMatch(accountCards.nodes.get('account-list').innerHTML,/data-action="import" data-id="pdd-a"/));
  check(()=>assert.match(accountCards.nodes.get('account-list').innerHTML,/data-action="import" data-id="jd-a"/));

  const confirmedBrowser=makeContext([]);let loaded=0;confirmedBrowser.context.load=async()=>{loaded++;};
  confirmedBrowser.setHandler(async url=>url.endsWith('/browser')?startResult:{status:'confirmed'});
  await confirmedBrowser.UI.browserLogin({provider:'pdd',id:'pdd-account'});await confirmedBrowser.flushTimers();
  check(()=>assert.equal(loaded,0));check(()=>assert.equal(confirmedBrowser.nodes.get('modal').open,true));
  check(()=>assert.match(confirmedBrowser.context.modalHtml,/授权已保存/));await confirmedBrowser.advance(1500);
  check(()=>assert.equal(loaded,0));check(()=>assert.equal(confirmedBrowser.nodes.get('modal').open,true));check(()=>assert.equal(confirmedBrowser.calls.filter(call=>call.url==='/api/dashboard').length,1));
  check(()=>assert.equal(confirmedBrowser.timerCount(),0));check(()=>assert.equal(confirmedBrowser.frameCalls.length,1));

  const verificationBrowser=makeContext([]);verificationBrowser.setHandler(async url=>url.endsWith('/browser')?startResult:{status:'verification_required'});
  await verificationBrowser.UI.browserLogin({provider:'pdd',id:'pdd-account'});await verificationBrowser.flushTimers();
  check(()=>assert.match(verificationBrowser.nodes.get('browser-login-status').textContent,/官方画面完成额外验证/));
  check(()=>assert.equal(verificationBrowser.nodes.get('browser-send-text').disabled,false));check(()=>assert.equal(verificationBrowser.timerCount(),1));
  verificationBrowser.context.closeModal();

  const expiredBrowser=makeContext([]);expiredBrowser.setHandler(async url=>url.endsWith('/browser')?startResult:{status:'expired'});
  await expiredBrowser.UI.browserLogin({provider:'pdd',id:'pdd-account'});await expiredBrowser.flushTimers();
  check(()=>assert.equal(expiredBrowser.nodes.get('browser-send-text').disabled,true));check(()=>assert.equal(expiredBrowser.timerCount(),0));
  check(()=>assert.match(expiredBrowser.nodes.get('browser-login-status').textContent,/已过期/));expiredBrowser.context.closeModal();

  const lateStart=makeContext([]);let resolveStart;lateStart.setHandler(()=>new Promise(resolve=>{resolveStart=resolve;}));
  const starting=lateStart.UI.browserLogin({provider:'pdd',id:'pdd-account'});lateStart.context.closeModal();resolveStart(startResult);await starting;
  check(()=>assert.equal(lateStart.nodes.get('modal').open,false));check(()=>assert.equal(lateStart.frameCalls.length,0));

  const busyFrame=makeContext([]);let resolveFrame;busyFrame.setHandler(async()=>startResult);
  busyFrame.setFrameHandler(()=>new Promise(resolve=>{resolveFrame=resolve;}));const loading=busyFrame.UI.browserLogin({provider:'pdd',id:'pdd-account'});
  await new Promise(resolve=>setImmediate(resolve));const frameImage=busyFrame.nodes.get('browser-login-frame');
  await busyFrame.nodes.get('browser-refresh-frame').onclick();frameImage.onpointerdown({pointerId:5,clientX:20,clientY:30,button:0});await frameImage.onpointerup({pointerId:5,clientX:20,clientY:30});
  check(()=>assert.equal(busyFrame.frameCalls.length,1));check(()=>assert.equal(busyFrame.calls.length,1));
  busyFrame.nodes.get('browser-input-text').value='SYNTHETIC_CLEAR_ON_CLOSE';busyFrame.context.closeModal();
  check(()=>assert.equal(busyFrame.frameCalls[0].options.signal.aborted,true));
  resolveFrame({ok:true,blob:async()=>({type:'image/png'})});await loading;
  check(()=>assert.equal(busyFrame.nodes.get('browser-input-text').value,''));check(()=>assert.equal(busyFrame.nodes.get('modal').open,false));
  check(()=>assert.equal(busyFrame.timerCount(),0));check(()=>assert.equal(busyFrame.revoked.length,0));

  const badFrame=makeContext([]);badFrame.setHandler(async()=>startResult);badFrame.setFrameHandler(async()=>({ok:true,blob:async()=>({type:'text/html'})}));
  await badFrame.UI.browserLogin({provider:'pdd',id:'pdd-account'});
  check(()=>assert.equal(badFrame.nodes.get('browser-send-text').disabled,true));
  check(()=>assert.match(badFrame.nodes.get('browser-login-error').textContent,/操作已暂停/));
  const beforeBadClick=badFrame.calls.length;badFrame.nodes.get('browser-login-frame').onpointerdown({pointerId:7,clientX:20,clientY:30,button:0});await badFrame.nodes.get('browser-login-frame').onpointerup({pointerId:7,clientX:20,clientY:30});
  check(()=>assert.equal(badFrame.calls.length,beforeBadClick));badFrame.context.closeModal();

  for(const phase of ['poll','input','frame']){
    const expiredHttp=makeContext([]),expiredError=new Error('SYNTHETIC_CHALLENGE_EXPIRED');expiredError.status=410;
    expiredHttp.setHandler(async url=>{if(url.endsWith('/browser'))return startResult;if(url.endsWith('/'+phase))throw expiredError;return {status:'pending',ok:true};});
    if(phase==='frame')expiredHttp.setFrameHandler(async()=>({ok:false,status:410}));
    await expiredHttp.UI.browserLogin({provider:'pdd',id:'pdd-account'});
    if(phase!=='frame')expiredHttp.nodes.get('browser-input-text').value='SYNTHETIC_SECRET_CLEAR_ON_EXPIRY';
    if(phase==='poll')await expiredHttp.flushTimers();
    if(phase==='input')await expiredHttp.nodes.get('browser-key-tab').onclick();
    check(()=>assert.equal(expiredHttp.nodes.get('browser-input-text').value,''));
    check(()=>assert.equal(expiredHttp.nodes.get('browser-send-text').disabled,true));
    check(()=>assert.equal(expiredHttp.timerCount(),0));
    check(()=>assert.match(expiredHttp.nodes.get('browser-login-status').textContent,/已过期.*重新打开登录/));
    const callsAfterExpiry=expiredHttp.calls.length,framesAfterExpiry=expiredHttp.frameCalls.length;
    await expiredHttp.flushTimers();await expiredHttp.nodes.get('browser-key-enter').onclick();await expiredHttp.nodes.get('browser-refresh-frame').onclick();
    check(()=>assert.equal(expiredHttp.calls.length,callsAfterExpiry));check(()=>assert.equal(expiredHttp.frameCalls.length,framesAfterExpiry));
    expiredHttp.context.closeModal();
  }

  const qrStart={...startResult,mode:'qr',qr_status:'ready',qr_image_url:'https://synthetic-untrusted.invalid/never-read.png'};
  const isolatedJd=makeContext([{id:'jd-owner',phone:'19900000001',owner:'合成京东家人',connections:[]}]);
  isolatedJd.setHandler(async url=>url.endsWith('/browser')?{...qrStart,viewport:{width:1280,height:900}}:{status:'pending'});
  await isolatedJd.UI.browserLogin({id:'jd-isolated',provider:'jd',phone_id:'jd-owner'});
  check(()=>assert.match(isolatedJd.context.modalTitle,/合成京东家人.*19900000001.*京东/));
  check(()=>assert.match(isolatedJd.context.modalHtml,/用京东 App 扫码登录/));check(()=>assert.doesNotMatch(isolatedJd.context.modalHtml,/拼多多|passport\.jd\.com/));
  check(()=>assert.equal(isolatedJd.calls[0].url,'/api/accounts/jd-isolated/browser'));
  check(()=>assert.match(isolatedJd.context.modalHtml,/width="1280" height="900"/));
  await isolatedJd.nodes.get('browser-show-web').onclick();isolatedJd.nodes.get('browser-login-frame').onpointerdown({clientX:190,clientY:100,pointerId:5});
  await isolatedJd.nodes.get('browser-login-frame').onpointerup({clientX:190,clientY:100,pointerId:5});
  check(()=>assert.equal(isolatedJd.calls.at(-1).body.kind,'click'));check(()=>assert.ok(isolatedJd.calls.at(-1).body.x>390));
  check(()=>assert.equal(isolatedJd.nodes.get('browser-frame-wrap').classList.contains('browser-frame-desktop'),true));
  check(()=>assert.equal(isolatedJd.nodes.get('browser-frame-wrap').dataset.zoom,'fit'));
  check(()=>assert.match(isolatedJd.context.modalHtml,/aria-controls="browser-frame-wrap">放大画面/));
  const zoomCleanup=isolatedJd.context.modalCleanup,zoomCalls=isolatedJd.calls.length,zoomFrames=isolatedJd.frameCalls.length,zoomTimers=isolatedJd.timerCount();
  isolatedJd.nodes.get('browser-input-text').value='SYNTHETIC_INPUT_REMAINS_LOCAL';
  isolatedJd.nodes.get('browser-toggle-zoom').onclick();
  check(()=>assert.equal(isolatedJd.nodes.get('browser-frame-wrap').dataset.zoom,'actual'));
  check(()=>assert.equal(isolatedJd.nodes.get('browser-toggle-zoom').textContent,'适应宽度'));
  check(()=>assert.equal(isolatedJd.nodes.get('browser-toggle-zoom').attributes['aria-pressed'],'true'));
  check(()=>assert.equal(isolatedJd.nodes.get('browser-input-text').value,'SYNTHETIC_INPUT_REMAINS_LOCAL'));
  check(()=>assert.equal(isolatedJd.context.modalCleanup,zoomCleanup));
  check(()=>assert.equal(isolatedJd.calls.length,zoomCalls));check(()=>assert.equal(isolatedJd.frameCalls.length,zoomFrames));check(()=>assert.equal(isolatedJd.timerCount(),zoomTimers));
  isolatedJd.nodes.get('browser-frame-wrap').scrollLeft=500;isolatedJd.nodes.get('browser-frame-wrap').scrollTop=250;
  isolatedJd.nodes.get('browser-login-frame').getBoundingClientRect=()=>({left:-490,top:-230,width:1280,height:900});
  isolatedJd.nodes.get('browser-login-frame').onpointerdown({clientX:210,clientY:170,pointerId:6});
  await isolatedJd.nodes.get('browser-login-frame').onpointerup({clientX:210,clientY:170,pointerId:6});
  check(()=>assert.equal(JSON.stringify(isolatedJd.calls.at(-1).body),JSON.stringify({kind:'click',x:700,y:400})));
  // A local pan must not turn into a remote drag unless the user enabled drag mode.
  const beforeLocalPan=isolatedJd.calls.length;
  isolatedJd.nodes.get('browser-login-frame').onpointerdown({clientX:210,clientY:170,pointerId:7});
  await isolatedJd.nodes.get('browser-login-frame').onpointerup({clientX:160,clientY:80,pointerId:7});
  check(()=>assert.equal(isolatedJd.calls.length,beforeLocalPan));
  isolatedJd.nodes.get('browser-toggle-zoom').onclick();
  check(()=>assert.equal(isolatedJd.nodes.get('browser-frame-wrap').dataset.zoom,'fit'));
  check(()=>assert.equal(isolatedJd.nodes.get('browser-toggle-zoom').textContent,'放大画面'));
  check(()=>assert.equal(isolatedJd.nodes.get('browser-toggle-zoom').attributes['aria-pressed'],'false'));
  check(()=>assert.equal(isolatedJd.nodes.get('browser-frame-wrap').scrollLeft,0));check(()=>assert.equal(isolatedJd.nodes.get('browser-frame-wrap').scrollTop,0));
  isolatedJd.context.closeModal();check(()=>assert.equal(isolatedJd.timerCount(),0));
  const closedZoomCalls=isolatedJd.calls.length;isolatedJd.nodes.get('browser-toggle-zoom').onclick();check(()=>assert.equal(isolatedJd.calls.length,closedZoomCalls));
  const jdEntry=makeContext([]);let jdFrameVersion=1;
  jdEntry.setHandler(async url=>url.endsWith('/browser')?{...startResult,viewport:{width:1280,height:900},expires_in:900}:{status:'pending',phase:'verification_required'});
  jdEntry.setFrameHandler(async()=>({ok:true,blob:async()=>({type:'image/png',arrayBuffer:async()=>new Uint8Array([137,80,78,71,jdFrameVersion]).buffer})}));
  await jdEntry.UI.browserLogin({provider:'jd',id:'synthetic-input'});
  const jdText=jdEntry.nodes.get('browser-input-text'),jdMode=jdEntry.nodes.get('browser-input-mode'),jdImage=jdEntry.nodes.get('browser-login-frame');
  check(()=>assert.ok(jdEntry.context.modalHtml.indexOf('id="browser-text-form"')<jdEntry.context.modalHtml.indexOf('id="browser-frame-wrap"')));
  check(()=>assert.match(jdEntry.context.modalHtml,/画面用于点选，<\/span><span>文字在此填写/));check(()=>assert.match(jdEntry.context.modalHtml,/先点官网验证码框/));check(()=>assert.match(jdEntry.context.modalHtml,/>填入选中框</));
  check(()=>assert.match(jdEntry.context.modalHtml,/<details class="browser-jd-help"><summary>操作帮助<\/summary>/));
  check(()=>assert.doesNotMatch(jdEntry.context.modalHtml,/<details class="browser-jd-help" open/));
  check(()=>assert.equal(jdText.attributes.inputmode,'numeric'));check(()=>assert.equal(jdText.attributes.autocomplete,'one-time-code'));
  const jdInitialCalls=jdEntry.calls.length,jdInitialFrames=jdEntry.frameCalls.length,jdInitialCleanup=jdEntry.context.modalCleanup;
  jdText.value='001234';jdText.oninput?.({type:'input'});jdText.onchange?.({type:'change'});
  check(()=>assert.equal(jdEntry.calls.length,jdInitialCalls));check(()=>assert.equal(jdEntry.frameCalls.length,jdInitialFrames));
  jdMode.value='text';jdMode.onchange();
  check(()=>assert.equal(jdText.attributes.inputmode,'text'));check(()=>assert.equal(jdText.attributes.autocomplete,'off'));check(()=>assert.equal(jdText.value,'001234'));check(()=>assert.equal(jdEntry.calls.length,jdInitialCalls));
  jdText.value='  SYNTHETIC_pássword!中文  ';await jdEntry.nodes.get('browser-text-form').onsubmit({preventDefault(){}});
  check(()=>assert.equal(jdEntry.calls.at(-1).body.kind,'type'));check(()=>assert.equal(jdEntry.calls.at(-1).body.text,'  SYNTHETIC_pássword!中文  '));check(()=>assert.equal(jdText.value,''));
  check(()=>assert.equal(jdEntry.calls.filter(call=>call.body?.kind==='key'||call.body?.kind==='click').length,0));
  jdMode.value='otp';jdMode.onchange();jdText.value='006789';await jdEntry.nodes.get('browser-text-form').onsubmit({preventDefault(){}});
  check(()=>assert.equal(jdEntry.calls.at(-1).body.kind,'type'));check(()=>assert.equal(jdEntry.calls.at(-1).body.text,'006789'));
  check(()=>assert.equal(jdEntry.context.modalCleanup,jdInitialCleanup));check(()=>assert.equal(jdEntry.calls.filter(call=>call.url.endsWith('/browser')).length,1));
  check(()=>assert.doesNotMatch(jdEntry.context.modalHtml+jdEntry.toasts.join('')+jdEntry.nodes.get('browser-login-status').textContent,/SYNTHETIC_pássword|006789/));
  const initialJdSource=jdImage.src,initialPrepared=jdEntry.preparedImages.length,disabledAssignments=[];let localDisabled=jdText.disabled;
  Object.defineProperty(jdText,'disabled',{get(){return localDisabled;},set(value){disabledAssignments.push(value);localDisabled=value;}});
  jdText.value='SYNTHETIC_PRESERVE_DURING_POLL';jdText.focus();jdEntry.nodes.get('browser-frame-wrap').scrollLeft=430;jdEntry.nodes.get('browser-frame-wrap').scrollTop=180;
  jdImage.onpointerdown({clientX:100,clientY:100,pointerId:23});await jdEntry.flushTimers();
  check(()=>assert.equal(jdImage.src,initialJdSource));check(()=>assert.equal(jdEntry.preparedImages.length,initialPrepared));check(()=>assert.equal(jdEntry.revoked.length,0));
  check(()=>assert.equal(disabledAssignments.includes(true),false));check(()=>assert.equal(jdText.value,'SYNTHETIC_PRESERVE_DURING_POLL'));check(()=>assert.equal(jdText.focused,true));
  check(()=>assert.equal(jdEntry.nodes.get('browser-frame-wrap').scrollLeft,430));check(()=>assert.equal(jdEntry.nodes.get('browser-frame-wrap').scrollTop,180));
  const beforeStalePointer=jdEntry.calls.length;await jdImage.onpointerup({clientX:100,clientY:100,pointerId:23});check(()=>assert.equal(jdEntry.calls.length,beforeStalePointer));
  // A changed frame stays offscreen until decoding finishes; its old frame is not clickable meanwhile.
  let completeDecode;jdFrameVersion=2;jdEntry.setDecodeHandler(()=>new Promise(resolve=>{completeDecode=resolve;}));await jdEntry.advance(1000);
  const changingFrame=jdEntry.nodes.get('browser-refresh-frame').onclick();await new Promise(resolve=>setImmediate(resolve));
  check(()=>assert.equal(jdImage.src,initialJdSource));check(()=>assert.equal(jdImage.classList.contains('hidden'),false));check(()=>assert.equal(jdEntry.revoked.length,0));check(()=>assert.equal(jdText.disabled,false));check(()=>assert.equal(jdEntry.nodes.get('browser-send-text').disabled,true));
  const callsWhileDecoding=jdEntry.calls.length;jdImage.onpointerdown({clientX:100,clientY:100,pointerId:24});await jdImage.onpointerup({clientX:100,clientY:100,pointerId:24});check(()=>assert.equal(jdEntry.calls.length,callsWhileDecoding));
  completeDecode();await changingFrame;check(()=>assert.notEqual(jdImage.src,initialJdSource));check(()=>assert.deepEqual(jdEntry.revoked,[initialJdSource]));check(()=>assert.equal(jdText.value,'SYNTHETIC_PRESERVE_DURING_POLL'));
  const decodedSource=jdImage.src;jdFrameVersion=3;jdEntry.setDecodeHandler(async()=>{throw new Error('SYNTHETIC_DECODE_FAILURE');});await jdEntry.advance(1000);await jdEntry.nodes.get('browser-refresh-frame').onclick();
  check(()=>assert.equal(jdImage.src,decodedSource));check(()=>assert.equal(jdImage.classList.contains('hidden'),false));check(()=>assert.equal(jdEntry.revoked.includes(decodedSource),false));check(()=>assert.match(jdEntry.nodes.get('browser-login-error').textContent,/官方画面暂未刷新/));
  // Closing during a later decode cannot revive this image or expose a new challenge.
  jdFrameVersion=4;jdEntry.setDecodeHandler(()=>new Promise(resolve=>{completeDecode=resolve;}));await jdEntry.advance(1000);const closingDecode=jdEntry.nodes.get('browser-refresh-frame').onclick();await new Promise(resolve=>setImmediate(resolve));
  jdEntry.context.closeModal();completeDecode();await closingDecode;
  check(()=>assert.equal(jdImage.src,undefined));check(()=>assert.equal(jdText.value,''));check(()=>assert.equal(jdEntry.timerCount(),0));check(()=>assert.equal(jdEntry.calls.filter(call=>call.url.endsWith('/browser')).length,1));
  check(()=>assert.equal(jdEntry.revoked.length,new Set(jdEntry.revoked).size));
  check(()=>assert.doesNotMatch(appSource,/jd-import-session|打开京东官方登录页/));
  const qr=makeContext([]);qr.setHandler(async url=>url.endsWith('/browser')?qrStart:{status:'pending',message:'请在官方画面完成登录，验证码仅在本人点击后发送。'});
  await qr.UI.browserLogin({provider:'pdd',id:'pdd-qr'});
  check(()=>assert.doesNotMatch(qr.context.modalHtml,/browser-toggle-zoom|browser-frame-desktop|browser-web-desktop|browser-input-mode|browser-jd-input/));
  check(()=>assert.equal(qr.nodes.get('browser-qr-pane').classList.contains('hidden'),false));
  check(()=>assert.equal(qr.nodes.get('browser-web-pane').classList.contains('hidden'),true));
  check(()=>assert.equal(qr.nodes.get('modal').classList.contains('detail-modal'),false));
  check(()=>assert.match(qr.context.modalHtml,/原设备上已登录该账号的拼多多 App/));
  check(()=>assert.equal(qr.frameCalls.length,1));
  check(()=>assert.equal(qr.frameCalls[0].url,'/api/browser-auth/synthetic-browser-challenge/qr.png'));
  check(()=>assert.equal(qr.frameCalls[0].options.cache,'no-store'));
  check(()=>assert.equal(qr.nodes.get('browser-send-text').disabled,true));
  check(()=>assert.equal(qr.nodes.get('browser-login-qr').classList.contains('hidden'),false));
  await qr.flushTimers();
  check(()=>assert.equal(qr.frameCalls.length,1)); // Polling does not regenerate or fetch a full remote-control frame.
  check(()=>assert.match(qr.nodes.get('browser-login-status').textContent,/原设备上已登录该账号的拼多多 App「扫一扫」.*App 中确认登录/));
  check(()=>assert.doesNotMatch(qr.nodes.get('browser-login-status').textContent,/验证码|官方画面完成登录/));
  await qr.nodes.get('browser-show-web').onclick();
  check(()=>assert.equal(qr.calls.filter(call=>call.url.endsWith('/browser')).length,1));
  check(()=>assert.equal(qr.frameCalls.at(-1).url,'/api/browser-auth/synthetic-browser-challenge/frame.png'));
  check(()=>assert.equal(qr.nodes.get('browser-web-pane').classList.contains('hidden'),false));
  check(()=>assert.equal(qr.nodes.get('browser-qr-pane').classList.contains('hidden'),true));
  check(()=>assert.equal(qr.nodes.get('browser-send-text').disabled,false));
  qr.nodes.get('browser-input-text').value='SYNTHETIC_CLEAR_ON_QR_RETURN';
  await qr.nodes.get('browser-show-qr').onclick();
  check(()=>assert.equal(qr.calls.filter(call=>call.url.endsWith('/browser')).length,1));
  check(()=>assert.equal(qr.frameCalls.at(-1).url,'/api/browser-auth/synthetic-browser-challenge/qr.png'));
  check(()=>assert.equal(qr.nodes.get('browser-input-text').value,''));
  check(()=>assert.equal(qr.calls.filter(call=>/\/input$|\/sms$/.test(call.url)).length,0));
  qr.context.closeModal();check(()=>assert.equal(qr.timerCount(),0));check(()=>assert.equal(qr.revoked.length,3));

  const qrConfirmed=makeContext([]);let qrLoaded=0;qrConfirmed.context.load=async()=>{qrLoaded++;};
  qrConfirmed.setHandler(async url=>url.endsWith('/browser')?qrStart:{status:'confirmed'});
  await qrConfirmed.UI.browserLogin({provider:'pdd',id:'pdd-qr'});await qrConfirmed.flushTimers();
  check(()=>assert.equal(qrLoaded,0));check(()=>assert.equal(qrConfirmed.nodes.get('modal').open,true));
  check(()=>assert.match(qrConfirmed.context.modalHtml,/授权已保存/));await qrConfirmed.advance(1500);
  check(()=>assert.equal(qrLoaded,0));check(()=>assert.equal(qrConfirmed.nodes.get('modal').open,true));
  check(()=>assert.equal(qrConfirmed.frameCalls.length,1));check(()=>assert.equal(qrConfirmed.timerCount(),0));
  check(()=>assert.equal(qrConfirmed.revoked.length,1));

  const qrVerification=makeContext([]);qrVerification.setHandler(async url=>url.endsWith('/browser')?qrStart:{status:'verification_required'});
  await qrVerification.UI.browserLogin({provider:'pdd',id:'pdd-qr'});await qrVerification.flushTimers();
  check(()=>assert.match(qrVerification.nodes.get('browser-login-status').textContent,/需要本人验证/));
  check(()=>assert.equal(qrVerification.nodes.get('browser-web-pane').classList.contains('hidden'),false));
  check(()=>assert.equal(qrVerification.calls.filter(call=>call.url.endsWith('/input')).length,0));qrVerification.context.closeModal();

  for(const failure of ['mime','not_ready','expired']){
    const failedQr=makeContext([]);failedQr.setHandler(async()=>qrStart);
    failedQr.setFrameHandler(async()=>failure==='mime'?{ok:true,blob:async()=>({type:'text/html'})}:{ok:false,status:failure==='expired'?410:409});
    await failedQr.UI.browserLogin({provider:'pdd',id:'pdd-qr'});
    check(()=>assert.equal(failedQr.nodes.get('browser-login-qr').src,undefined));
    check(()=>assert.equal(failedQr.nodes.get('browser-send-text').disabled,true));
    check(()=>assert.equal(failedQr.revoked.length,0));
    check(()=>assert.equal(failedQr.frameCalls.every(call=>call.url.endsWith('/qr.png')),true));
    if(failure==='expired'){
      check(()=>assert.match(failedQr.nodes.get('browser-login-status').textContent,/二维码已过期.*重新生成二维码/));
      check(()=>assert.equal(failedQr.timerCount(),1));check(()=>assert.equal(failedQr.nodes.get('browser-qr-regenerate').disabled,false));
    }else check(()=>assert.match(failedQr.nodes.get('browser-login-error').textContent,failure==='mime'?/二维码暂未加载/:/二维码尚未就绪/));
    failedQr.context.closeModal();
  }

  const closingQr=makeContext([]);let resolveClosingQr;closingQr.setHandler(async()=>qrStart);
  closingQr.setFrameHandler(()=>new Promise(resolve=>{resolveClosingQr=resolve;}));
  const waitingQr=closingQr.UI.browserLogin({provider:'pdd',id:'pdd-qr'});await new Promise(resolve=>setImmediate(resolve));
  const closingImage=closingQr.nodes.get('browser-login-qr');closingQr.context.closeModal();
  check(()=>assert.equal(closingQr.frameCalls[0].options.signal.aborted,true));
  resolveClosingQr({ok:true,blob:async()=>({type:'image/png'})});await waitingQr;
  check(()=>assert.equal(closingImage.src,undefined));check(()=>assert.equal(closingQr.timerCount(),0));
  check(()=>assert.equal(closingQr.nodes.get('modal').open,false));

  const toggledQr=makeContext([]);toggledQr.setHandler(async()=>qrStart);await toggledQr.UI.browserLogin({provider:'pdd',id:'pdd-qr'});
  let resolveOldWeb,resolveNewQr;toggledQr.setFrameHandler(url=>new Promise(resolve=>{if(url.endsWith('/frame.png'))resolveOldWeb=resolve;else resolveNewQr=resolve;}));
  const openingWeb=toggledQr.nodes.get('browser-show-web').onclick();await new Promise(resolve=>setImmediate(resolve));
  const returningQr=toggledQr.nodes.get('browser-show-qr').onclick();await new Promise(resolve=>setImmediate(resolve));
  check(()=>assert.equal(toggledQr.frameCalls[1].options.signal.aborted,true));
  resolveOldWeb({ok:true,blob:async()=>({type:'image/png'})});await openingWeb;
  check(()=>assert.equal(toggledQr.nodes.get('browser-login-frame').src,undefined));
  check(()=>assert.equal(toggledQr.nodes.get('browser-qr-wrap')['aria-busy'],'true'));
  resolveNewQr({ok:true,blob:async()=>({type:'image/png'})});await returningQr;
  check(()=>assert.equal(toggledQr.nodes.get('browser-login-qr').classList.contains('hidden'),false));
  check(()=>assert.equal(toggledQr.nodes.get('browser-qr-wrap')['aria-busy'],'false'));toggledQr.context.closeModal();

  const restartedQr=makeContext([]);let starts=0,resolveOldQr;
  restartedQr.setHandler(async url=>url.endsWith('/browser')?{...qrStart,challenge_id:'synthetic-qr-'+(++starts)}:{status:'pending'});
  restartedQr.setFrameHandler(url=>url.includes('synthetic-qr-1')?new Promise(resolve=>{resolveOldQr=resolve;}):Promise.resolve({ok:true,blob:async()=>({type:'image/png'})}));
  const firstQr=restartedQr.UI.browserLogin({provider:'pdd',id:'pdd-qr'});await new Promise(resolve=>setImmediate(resolve));
  await restartedQr.nodes.get('browser-qr-regenerate').onclick();
  const newQrImage=restartedQr.nodes.get('browser-login-qr'),newQrSrc=newQrImage.src;
  check(()=>assert.equal(starts,2));check(()=>assert.equal(restartedQr.frameCalls[0].options.signal.aborted,true));
  check(()=>assert.equal(restartedQr.frameCalls.at(-1).url,'/api/browser-auth/synthetic-qr-2/qr.png'));
  resolveOldQr({ok:true,blob:async()=>({type:'image/png'})});await firstQr;
  check(()=>assert.equal(newQrImage.src,newQrSrc));check(()=>assert.equal(restartedQr.timerCount(),1));
  check(()=>assert.equal(restartedQr.calls.filter(call=>/\/input$|\/sms$/.test(call.url)).length,0));restartedQr.context.closeModal();

  const staleQrPoll=makeContext([]);let pollStartCount=0,resolveStalePoll,staleLoads=0;
  staleQrPoll.context.load=async()=>{staleLoads++;};
  staleQrPoll.setHandler(async url=>{if(url.endsWith('/browser'))return {...qrStart,challenge_id:'synthetic-poll-'+(++pollStartCount)};return new Promise(resolve=>{resolveStalePoll=resolve;});});
  await staleQrPoll.UI.browserLogin({provider:'pdd',id:'pdd-qr'});const oldQrPoll=staleQrPoll.flushTimers();await new Promise(resolve=>setImmediate(resolve));
  const stalePollSignal=staleQrPoll.calls.at(-1).signal;
  await staleQrPoll.nodes.get('browser-qr-regenerate').onclick();check(()=>assert.equal(stalePollSignal.aborted,true));resolveStalePoll({status:'confirmed'});await oldQrPoll;
  check(()=>assert.equal(staleLoads,0));check(()=>assert.equal(staleQrPoll.nodes.get('modal').open,true));
  check(()=>assert.equal(staleQrPoll.frameCalls.at(-1).url,'/api/browser-auth/synthetic-poll-2/qr.png'));
  check(()=>assert.equal(staleQrPoll.timerCount(),1));staleQrPoll.context.closeModal();

  const rejectedQr=makeContext([]);let rejectedStarts=0,rejectedLoads=0;
  rejectedQr.context.state.parcels=[{id:'synthetic-keep-existing-parcel'}];rejectedQr.context.load=async()=>{rejectedLoads++;};
  rejectedQr.setHandler(async url=>url.endsWith('/browser')?{...qrStart,challenge_id:'synthetic-failed-qr-'+(++rejectedStarts)}:{status:'pending',qr_status:'failed',message:'请在官方画面完成登录。'});
  await rejectedQr.UI.browserLogin({provider:'pdd',id:'pdd-qr'});await rejectedQr.flushTimers();
  check(()=>assert.equal(rejectedQr.nodes.get('browser-login-qr').src,undefined));
  check(()=>assert.equal(rejectedQr.nodes.get('browser-login-qr').classList.contains('hidden'),true));
  check(()=>assert.equal(rejectedQr.revoked.length,1));
  check(()=>assert.match(rejectedQr.nodes.get('browser-login-status').textContent,/官网已提示二维码失效或加载失败.*重新生成二维码/));
  check(()=>assert.equal(rejectedQr.frameCalls.length,1));check(()=>assert.equal(rejectedQr.timerCount(),2));
  check(()=>assert.equal(rejectedQr.nodes.get('browser-show-web').disabled,false));
  check(()=>assert.equal(rejectedQr.nodes.get('browser-qr-regenerate').disabled,false));
  check(()=>assert.equal(rejectedLoads,0));check(()=>assert.equal(rejectedQr.context.state.parcels[0].id,'synthetic-keep-existing-parcel'));
  await rejectedQr.flushTimers();
  check(()=>assert.equal(rejectedQr.frameCalls.length,1));check(()=>assert.equal(rejectedQr.revoked.length,1));
  // Once the official page reported failure, a later generic pending/ready
  // response cannot silently resurrect the same challenge's old screenshot.
  rejectedQr.setHandler(async url=>url.endsWith('/browser')?{...qrStart,challenge_id:'synthetic-failed-qr-'+(++rejectedStarts)}:{status:'pending',qr_status:'ready'});
  await rejectedQr.flushTimers();check(()=>assert.equal(rejectedQr.frameCalls.length,1));
  await rejectedQr.nodes.get('browser-show-web').onclick();
  check(()=>assert.equal(rejectedQr.frameCalls.at(-1).url,'/api/browser-auth/synthetic-failed-qr-1/frame.png'));
  await rejectedQr.nodes.get('browser-show-qr').onclick();
  check(()=>assert.equal(rejectedQr.frameCalls.length,2));check(()=>assert.equal(rejectedQr.nodes.get('browser-login-qr').src,undefined));
  check(()=>assert.match(rejectedQr.nodes.get('browser-login-status').textContent,/官网已提示二维码失效或加载失败/));
  await rejectedQr.nodes.get('browser-qr-regenerate').onclick();
  check(()=>assert.equal(rejectedStarts,2));
  check(()=>assert.equal(rejectedQr.frameCalls.at(-1).url,'/api/browser-auth/synthetic-failed-qr-2/qr.png'));
  check(()=>assert.equal(rejectedQr.nodes.get('browser-login-qr').classList.contains('hidden'),false));
  check(()=>assert.equal(rejectedQr.calls.filter(call=>/\/sms$|\/input$/.test(call.url)).length,0));rejectedQr.context.closeModal();

  for(const qr_status of ['loading','unavailable']){
    const changingQr=makeContext([]);let nextResult={status:'pending',qr_status};
    changingQr.setHandler(async url=>url.endsWith('/browser')?qrStart:nextResult);
    await changingQr.UI.browserLogin({provider:'pdd',id:'pdd-qr'});await changingQr.flushTimers();
    check(()=>assert.equal(changingQr.nodes.get('browser-login-qr').src,undefined));
    check(()=>assert.equal(changingQr.frameCalls.length,1));
    check(()=>assert.doesNotMatch(changingQr.nodes.get('browser-login-status').textContent,/扫一扫/));
    nextResult={status:'verification_required',qr_status,message:'合成官方额外验证要求，请本人处理。'};
    await changingQr.flushTimers();
    check(()=>assert.match(changingQr.nodes.get('browser-login-status').textContent,/需要本人验证.*合成官方额外验证要求/));
    check(()=>assert.doesNotMatch(changingQr.nodes.get('browser-login-status').textContent,/正在加载二维码|未提供可用二维码/));
    nextResult={status:'confirmed',qr_status};let confirmedLoads=0;changingQr.context.load=async()=>{confirmedLoads++;};
    await changingQr.flushTimers();check(()=>assert.equal(confirmedLoads,0));await changingQr.advance(1500);check(()=>assert.equal(confirmedLoads,0));check(()=>assert.equal(changingQr.nodes.get('modal').open,true));
  }

  const confirmedDespiteQrFailure=makeContext([]);let confirmedDespiteLoads=0;
  confirmedDespiteQrFailure.context.load=async()=>{confirmedDespiteLoads++;};
  confirmedDespiteQrFailure.setHandler(async url=>url.endsWith('/browser')?qrStart:{status:'confirmed',qr_status:'failed'});
  await confirmedDespiteQrFailure.UI.browserLogin({provider:'pdd',id:'pdd-qr'});await confirmedDespiteQrFailure.flushTimers();
  check(()=>assert.equal(confirmedDespiteLoads,0));await confirmedDespiteQrFailure.advance(1500);
  check(()=>assert.equal(confirmedDespiteLoads,0));check(()=>assert.equal(confirmedDespiteQrFailure.nodes.get('modal').open,true));
  check(()=>assert.equal(confirmedDespiteQrFailure.timerCount(),0));

  // The system's window countdown is not a claim about the official QR TTL.
  const clockQr=makeContext([]);let clockStarts=0;
  clockQr.setHandler(async url=>url.endsWith('/browser')?(clockStarts++,{...qrStart,expires_in:125}):{status:'pending',phase:'waiting_scan'});
  await clockQr.UI.browserLogin({provider:'jd',id:'synthetic-clock'});
  check(()=>assert.equal(clockQr.nodes.get('browser-login-clock').textContent,'登录窗口剩余 02:05'));
  await clockQr.advance(1000);check(()=>assert.equal(clockQr.nodes.get('browser-login-clock').textContent,'登录窗口剩余 02:04'));
  await clockQr.advance(124000);check(()=>assert.match(clockQr.nodes.get('browser-login-clock').textContent,/00:00.*等待平台确认/));
  await clockQr.advance(90000);check(()=>assert.equal(clockStarts,1)); // Neither 90s nor countdown zero refreshes a QR.
  check(()=>assert.equal(clockQr.intervalCount(),0));clockQr.context.closeModal();check(()=>assert.equal(clockQr.timerCount(),0));
  const missingTtl=makeContext([]);missingTtl.setHandler(async()=>qrStart);await missingTtl.UI.browserLogin({provider:'pdd',id:'synthetic-no-ttl'});
  check(()=>assert.equal(missingTtl.nodes.get('browser-login-clock').textContent,'平台未提供登录窗口期限'));missingTtl.context.closeModal();

  // Explicit expiration renews after ten seconds, never more than twice per open flow.
  const autoQr=makeContext([]),autoTimes=[];
  autoQr.setHandler(async url=>url.endsWith('/browser')?(autoTimes.push(autoQr.context.Date.now()),{...qrStart,expires_in:900,challenge_id:'synthetic-auto-'+autoTimes.length}):{status:'expired'});
  await autoQr.UI.browserLogin({provider:'pdd',id:'synthetic-auto'});await autoQr.advance(3500);
  check(()=>assert.match(autoQr.nodes.get('browser-renew-note').textContent,/10 秒后自动更新/));
  await autoQr.advance(9999);check(()=>assert.equal(autoTimes.length,1));await autoQr.advance(1);check(()=>assert.equal(autoTimes.length,2));
  await autoQr.advance(13500);check(()=>assert.equal(autoTimes.length,3));
  await autoQr.advance(63500);check(()=>assert.equal(autoTimes.length,3));
  check(()=>assert.match(autoQr.nodes.get('browser-renew-note').textContent,/已自动更新两次/));
  check(()=>assert.ok(autoTimes.slice(1).every((time,index)=>time-autoTimes[index]>=10000)));
  check(()=>assert.equal(autoQr.calls.some(call=>/\/input$|\/sms$/.test(call.url)),false));autoQr.context.closeModal();
  check(()=>assert.equal(autoQr.intervalCount(),0));check(()=>assert.equal(autoQr.timerCount(),0));

  const failedAuto=makeContext([]);let failedAutoStarts=0;
  failedAuto.setHandler(async url=>url.endsWith('/browser')?(failedAutoStarts++,{...qrStart,expires_in:900}):{status:'pending',qr_status:'failed'});
  await failedAuto.UI.browserLogin({provider:'jd',id:'synthetic-failed-auto'});await failedAuto.advance(3500);
  check(()=>assert.equal(failedAuto.nodes.get('browser-qr-state').classList.contains('hidden'),false));
  await failedAuto.advance(9999);check(()=>assert.equal(failedAutoStarts,1));await failedAuto.advance(1);check(()=>assert.equal(failedAutoStarts,2));failedAuto.context.closeModal();
  const initiallyFailed=makeContext([]);let initialFailures=0;
  initiallyFailed.setHandler(async url=>url.endsWith('/browser')?(initialFailures++,{...qrStart,qr_status:'failed',expires_in:900}):{status:'pending'});
  await initiallyFailed.UI.browserLogin({provider:'pdd',id:'synthetic-initial-failure'});await initiallyFailed.advance(9999);
  check(()=>assert.equal(initialFailures,1));await initiallyFailed.advance(1);check(()=>assert.equal(initialFailures,2));initiallyFailed.context.closeModal();

  // A scan or official verification always wins over an invalid QR overlay.
  for(const phase of ['scanned','verifying','verification_required']){
    const protectedQr=makeContext([]);let protectedStarts=0;
    protectedQr.setHandler(async url=>url.endsWith('/browser')?(protectedStarts++,{...qrStart,expires_in:900}):{status:phase==='verification_required'?phase:'pending',phase,qr_status:'failed'});
    await protectedQr.UI.browserLogin({provider:'jd',id:'synthetic-protected'});await protectedQr.advance(3500);
    check(()=>assert.match(protectedQr.nodes.get('browser-login-status').textContent,phase==='scanned'?/已扫码待手机确认/:phase==='verifying'?/官方验证中/:/需要本人验证/));
    await protectedQr.advance(30000);check(()=>assert.equal(protectedStarts,1));
    if(phase==='verification_required'){
      check(()=>assert.equal(protectedQr.nodes.get('browser-web-pane').classList.contains('hidden'),false));
      check(()=>assert.equal(protectedQr.intervalCount(),0));
    }
    check(()=>assert.equal(protectedQr.calls.filter(call=>/\/input$|\/sms$/.test(call.url)).length,0));protectedQr.context.closeModal();
    check(()=>assert.equal(protectedQr.timerCount(),0));check(()=>assert.equal(protectedQr.intervalCount(),0));
  }
  const cancelAuto=makeContext([]);let cancelStarts=0,cancelPolls=0;
  cancelAuto.setHandler(async url=>url.endsWith('/browser')?(cancelStarts++,{...qrStart,expires_in:900}):{status:'pending',qr_status:'failed',phase:++cancelPolls===1?'waiting_scan':'scanned'});
  await cancelAuto.UI.browserLogin({provider:'pdd',id:'synthetic-scan-race'});await cancelAuto.advance(7000);
  check(()=>assert.equal(cancelAuto.nodes.get('browser-renew-note').textContent,''));
  await cancelAuto.advance(20000);check(()=>assert.equal(cancelStarts,1));
  cancelAuto.setHandler(async()=>({status:'pending',phase:'waiting_scan',qr_status:'ready'}));await cancelAuto.advance(3500);
  check(()=>assert.match(cancelAuto.nodes.get('browser-login-status').textContent,/已扫码待手机确认/));cancelAuto.context.closeModal();

  const humanQr=makeContext([]);let humanStarts=0;
  humanQr.setHandler(async url=>url.endsWith('/browser')?(humanStarts++,{...qrStart,expires_in:900}):{status:'pending',qr_status:'failed'});
  await humanQr.UI.browserLogin({provider:'pdd',id:'synthetic-human'});await humanQr.nodes.get('browser-show-web').onclick();
  await humanQr.nodes.get('browser-key-tab').onclick();await humanQr.advance(30000);
  check(()=>assert.equal(humanStarts,1));check(()=>assert.equal(humanQr.calls.filter(call=>call.url.endsWith('/input')).length,1));humanQr.context.closeModal();

  const cancelledRenewal=makeContext([]);let cancelledStarts=0;
  cancelledRenewal.setHandler(async url=>url.endsWith('/browser')?(cancelledStarts++,{...qrStart,expires_in:900}):{status:'expired'});
  await cancelledRenewal.UI.browserLogin({provider:'jd',id:'synthetic-close'});await cancelledRenewal.advance(3500);
  const closedSignal=cancelledRenewal.calls.at(-1).signal;cancelledRenewal.context.closeModal();await cancelledRenewal.advance(30000);
  check(()=>assert.equal(cancelledStarts,1));check(()=>assert.equal(closedSignal.aborted,true));
  check(()=>assert.equal(cancelledRenewal.timerCount(),0));check(()=>assert.equal(cancelledRenewal.intervalCount(),0));
  const closeSuccess=makeContext([]);let closedLoads=0;closeSuccess.context.load=async()=>{closedLoads++;};
  closeSuccess.setHandler(async url=>url.endsWith('/browser')?{...qrStart,expires_in:900}:{status:'confirmed'});
  await closeSuccess.UI.browserLogin({provider:'pdd',id:'synthetic-success-close'});await closeSuccess.advance(3500);
  closeSuccess.context.closeModal();await closeSuccess.advance(1500);check(()=>assert.equal(closedLoads,0));check(()=>assert.equal(closeSuccess.timerCount(),0));

  // Our own navigation denial is not an upstream captcha or a reason to replace
  // an already scanned candidate. No diagnostic address crosses into the UI.
  const serviceBlocked=makeContext([]);let serviceStarts=0,servicePolls=0;
  serviceBlocked.setHandler(async url=>url.endsWith('/browser')?(serviceStarts++,{...qrStart,expires_in:900}):++servicePolls===1?{status:'pending',qr_status:'failed',phase:'waiting_scan'}:{status:'pending',qr_status:'unavailable',phase:'verifying',login_problem:'service_navigation',navigation:{host:'SYNTHETIC_PRIVATE_HOST',path:'/SYNTHETIC_PRIVATE_PATH'},message:'SYNTHETIC_PRIVATE_MESSAGE'});
  await serviceBlocked.UI.browserLogin({provider:'jd',id:'synthetic-service-blocked'});await serviceBlocked.advance(3500);
  check(()=>assert.match(serviceBlocked.nodes.get('browser-renew-note').textContent,/10 秒后自动更新/));await serviceBlocked.advance(3500);
  check(()=>assert.match(serviceBlocked.nodes.get('browser-login-status').textContent,/本服务暂时拦住了京东登录跳转/));
  check(()=>assert.match(serviceBlocked.nodes.get('browser-login-status').textContent,/不表示京东要求额外验证/));
  check(()=>assert.doesNotMatch(serviceBlocked.nodes.get('browser-login-status').textContent,/官方验证中|SYNTHETIC_PRIVATE/));
  check(()=>assert.equal(serviceBlocked.nodes.get('browser-renew-note').textContent,''));
  check(()=>assert.equal(serviceBlocked.nodes.get('browser-login-qr').classList.contains('hidden'),true));
  check(()=>assert.match(serviceBlocked.nodes.get('browser-qr-state').textContent,/请保留当前会话/));
  await serviceBlocked.advance(30000);check(()=>assert.equal(serviceStarts,1));check(()=>assert.equal(serviceBlocked.nodes.get('modal').open,true));check(()=>assert.equal(serviceBlocked.calls.filter(call=>/\/input$|\/sms$/.test(call.url)).length,0));
  serviceBlocked.setHandler(async()=>({status:'pending'}));await serviceBlocked.advance(3500);check(()=>assert.match(serviceBlocked.nodes.get('browser-login-status').textContent,/本服务暂时拦住/)); // Busy public poll has no new phase.
  let serviceLoads=0;serviceBlocked.context.load=async()=>{serviceLoads++;};serviceBlocked.setHandler(async()=>({status:'confirmed',login_problem:'service_navigation',qr_status:'failed'}));await serviceBlocked.advance(3500);
  check(()=>assert.match(serviceBlocked.context.modalHtml,/授权已保存/));check(()=>assert.doesNotMatch(serviceBlocked.context.modalHtml,/登录跳转|SYNTHETIC_PRIVATE/));
  await serviceBlocked.advance(1500);check(()=>assert.equal(serviceLoads,0));check(()=>assert.equal(serviceBlocked.nodes.get('modal').open,true));check(()=>assert.equal(serviceBlocked.timerCount(),0));check(()=>assert.equal(serviceBlocked.intervalCount(),0));
  const serviceOfficialVerification=makeContext([]);serviceOfficialVerification.setHandler(async url=>url.endsWith('/browser')?qrStart:{status:'verification_required',login_problem:'service_navigation',phase:'verification_required'});await serviceOfficialVerification.UI.browserLogin({provider:'jd',id:'synthetic-official-verification'});await serviceOfficialVerification.flushTimers();check(()=>assert.match(serviceOfficialVerification.nodes.get('browser-login-status').textContent,/需要本人验证/));check(()=>assert.doesNotMatch(serviceOfficialVerification.nodes.get('browser-login-status').textContent,/本服务暂时拦住/));check(()=>assert.equal(serviceOfficialVerification.nodes.get('browser-web-pane').classList.contains('hidden'),false));serviceOfficialVerification.context.closeModal();check(()=>assert.equal(serviceOfficialVerification.timerCount(),0));
  for(const provider of ['jd','pdd']){const unknownProblem=makeContext([]);unknownProblem.setHandler(async url=>url.endsWith('/browser')?qrStart:{status:'pending',phase:'verifying',login_problem:provider==='jd'?'SYNTHETIC_UNKNOWN':'service_navigation'});await unknownProblem.UI.browserLogin({provider,id:'synthetic-marker-'+provider});await unknownProblem.flushTimers();check(()=>assert.doesNotMatch(unknownProblem.nodes.get('browser-login-status').textContent,/本服务暂时拦住/));unknownProblem.context.closeModal();}

  const legacyStart={challenge_id:'synthetic-cainiao',image_url:'/api/auth/synthetic-cainiao/qr.png',expires_in:600};
  const legacyClock=makeContext([]);legacyClock.setHandler(async url=>url.endsWith('/qr')?legacyStart:{status:'pending'});
  await legacyClock.UI.qrLogin({provider:'cainiao',id:'synthetic-cainiao',phone:'19900000001'});
  check(()=>assert.match(legacyClock.context.modalTitle,/19900000001/));check(()=>assert.equal(legacyClock.nodes.get('qr-clock').textContent,'登录窗口剩余 10:00'));
  await legacyClock.advance(1000);check(()=>assert.equal(legacyClock.nodes.get('qr-clock').textContent,'登录窗口剩余 09:59'));
  legacyClock.context.closeModal();check(()=>assert.equal(legacyClock.timerCount(),0));check(()=>assert.equal(legacyClock.intervalCount(),0));
  const legacyAuto=makeContext([]);let legacyStarts=0;
  legacyAuto.setHandler(async url=>url.endsWith('/qr')?(legacyStarts++,legacyStart):{status:'expired'});
  await legacyAuto.UI.qrLogin({provider:'cainiao',id:'synthetic-cainiao'});await legacyAuto.advance(9999);check(()=>assert.equal(legacyStarts,1));
  await legacyAuto.advance(1);check(()=>assert.equal(legacyStarts,2));await legacyAuto.advance(10000);check(()=>assert.equal(legacyStarts,3));
  await legacyAuto.advance(60000);check(()=>assert.equal(legacyStarts,3));check(()=>assert.match(legacyAuto.nodes.get('qr-renew-note').textContent,/已自动更新两次/));legacyAuto.context.closeModal();
  const legacyScanned=makeContext([]);let legacyScannedStarts=0,legacyPolls=0;
  legacyScanned.setHandler(async url=>url.endsWith('/qr')?(legacyScannedStarts++,legacyStart):{status:++legacyPolls===1?'scanned':'expired'});
  await legacyScanned.UI.qrLogin({provider:'cainiao',id:'synthetic-cainiao'});
  check(()=>assert.match(legacyScanned.nodes.get('qr-status').textContent,/已扫码待手机确认/));
  await legacyScanned.advance(60000);check(()=>assert.equal(legacyScannedStarts,1));check(()=>assert.equal(legacyScanned.calls.some(call=>call.url.endsWith('/sms')),false));legacyScanned.context.closeModal();
  const legacyConfirmed=makeContext([]);let legacyLoads=0;legacyConfirmed.context.load=async()=>{legacyLoads++;};
  legacyConfirmed.setHandler(async url=>url.endsWith('/qr')?legacyStart:{status:'confirmed'});
  await legacyConfirmed.UI.qrLogin({provider:'cainiao',id:'synthetic-cainiao'});check(()=>assert.equal(legacyLoads,0));
  check(()=>assert.match(legacyConfirmed.context.modalHtml,/授权已保存/));await legacyConfirmed.advance(1499);check(()=>assert.equal(legacyLoads,0));
  await legacyConfirmed.advance(1);check(()=>assert.equal(legacyLoads,0));check(()=>assert.equal(legacyConfirmed.nodes.get('modal').open,true));legacyConfirmed.nodes.get('login-complete-close').onclick();check(()=>assert.equal(legacyConfirmed.nodes.get('modal').open,false));
  const legacyLate=makeContext([]);let resolveLegacy;legacyLate.setHandler(()=>new Promise(resolve=>{resolveLegacy=resolve;}));
  const lateLegacy=legacyLate.UI.qrLogin({provider:'cainiao',id:'synthetic-cainiao'});const legacySignal=legacyLate.calls[0].signal;legacyLate.context.closeModal();
  resolveLegacy(legacyStart);await lateLegacy;check(()=>assert.equal(legacySignal.aborted,true));check(()=>assert.equal(legacyLate.nodes.get('modal').open,false));check(()=>assert.equal(legacyLate.timerCount(),0));
  const legacyRace=makeContext([]);let resolveLegacyPoll,legacyRaceLoads=0;legacyRace.context.load=async()=>{legacyRaceLoads++;};
  legacyRace.setHandler(url=>url.endsWith('/qr')?Promise.resolve(legacyStart):new Promise(resolve=>{resolveLegacyPoll=resolve;}));
  const oldLegacy=legacyRace.UI.qrLogin({provider:'cainiao',id:'synthetic-old'});await new Promise(resolve=>setImmediate(resolve));
  const oldLegacySignal=legacyRace.calls.at(-1).signal;
  legacyRace.setHandler(async url=>url.endsWith('/qr')?{...legacyStart,challenge_id:'synthetic-new'}:{status:'scanned'});
  await legacyRace.UI.qrLogin({provider:'cainiao',id:'synthetic-new'});resolveLegacyPoll({status:'confirmed'});await oldLegacy;
  check(()=>assert.equal(oldLegacySignal.aborted,true));check(()=>assert.equal(legacyRaceLoads,0));
  check(()=>assert.match(legacyRace.nodes.get('qr-status').textContent,/已扫码待手机确认/));legacyRace.context.closeModal();

  // All identities below are synthetic. A card's target is never evidence of
  // the platform identity, and only a deliberate confirmation may save one.
  const identityPhones=[{id:'identity-a',owner:'合成甲',phone:'19900000001',connections:[]},{id:'identity-b',owner:'合成乙',phone:'19900000002',connections:[]}];
  const identityAccount={id:'identity-source',provider:'cainiao',phone_id:'identity-a',phone:'19900000001',has_credentials:false,enabled:true};
  const identityResult=(extra={})=>({status:'identity_required',account_id:'identity-source',provider:'cainiao',login_identity:{status:'unverified',target_phone:'19900000001',reported_phone:'',account_name:'合成平台昵称',can_move:false,...extra}});
  const confirmedIdentity=(phone='19900000001',extra={})=>({ok:true,status:'confirmed',account_id:'identity-saved',source_account_id:'identity-source',provider:'cainiao',credentials_version:2,login_identity:{status:'confirmed',target_phone:phone,reported_phone:'',account_name:'合成平台昵称',...extra}});
  async function identityView(identity,settings={}){
    const view=makeContext(identityPhones.map(phone=>({...phone,connections:[]})),settings);view.context.state.providers=['cainiao','jd','pdd','fengchao'];view.context.state.accounts=[{...identityAccount}];
    view.setHandler(async url=>url.endsWith('/qr')?legacyStart:url.endsWith('/poll')?identityResult(identity):{});
    await view.UI.qrLogin(identityAccount);return view;
  }
  const unverifiedIdentity=await identityView({}, {preference:false});
  check(()=>assert.equal(unverifiedIdentity.nodes.get('modal-title').textContent,'本次目标：合成甲 · 19900000001 · 菜鸟'));
  check(()=>assert.match(unverifiedIdentity.context.modalHtml,/平台未提供可核对的手机号/));check(()=>assert.doesNotMatch(unverifiedIdentity.context.modalHtml,/平台手机号<\/dt><dd>19900000001/));
  check(()=>assert.match(unverifiedIdentity.context.modalHtml,/尚未保存这次候选授权/));check(()=>assert.equal(unverifiedIdentity.calls.some(call=>call.url.endsWith('/confirm-identity')),false));
  check(()=>assert.equal(unverifiedIdentity.context.state.accounts[0].has_credentials,false));
  check(()=>assert.equal(unverifiedIdentity.timerCount(),0));check(()=>assert.equal(unverifiedIdentity.intervalCount(),0));
  const beforeNoAck=unverifiedIdentity.calls.length;await unverifiedIdentity.nodes.get('login-identity-current').onclick();
  check(()=>assert.equal(unverifiedIdentity.calls.length,beforeNoAck));check(()=>assert.match(unverifiedIdentity.nodes.get('login-identity-error').textContent,/勾选确认/));
  unverifiedIdentity.nodes.get('login-identity-ack').checked=true;unverifiedIdentity.nodes.get('login-identity-phone').value='identity-b';
  unverifiedIdentity.setHandler(async url=>url.endsWith('/confirm-identity')?confirmedIdentity('19900000002'):{});
  await unverifiedIdentity.nodes.get('login-identity-other').onclick();
  const identitySave=unverifiedIdentity.calls.find(call=>call.url.endsWith('/confirm-identity'));
  check(()=>assert.deepEqual(JSON.parse(JSON.stringify(identitySave.body)),{phone_id:'identity-b',acknowledge_unverified:true}));check(()=>assert.equal(identitySave.url,'/api/auth/synthetic-cainiao/confirm-identity'));
  check(()=>assert.match(unverifiedIdentity.context.modalHtml,/授权已保存/));check(()=>assert.match(unverifiedIdentity.context.modalHtml,/已保存到家人号码：<strong>19900000002/));
  check(()=>assert.equal(unverifiedIdentity.nodes.get('modal-title').textContent,'本次目标：合成甲 · 19900000001 · 菜鸟'));
  await unverifiedIdentity.advance(60000);check(()=>assert.equal(unverifiedIdentity.nodes.get('modal').open,true));check(()=>assert.equal(unverifiedIdentity.timerCount(),0));
  unverifiedIdentity.nodes.get('login-complete-close').onclick();check(()=>assert.equal(unverifiedIdentity.nodes.get('modal').open,false));

  const mismatchedIdentity=await identityView({status:'mismatch',reported_phone:'19900000002',can_move:true,suggested_phone_id:'identity-b',suggested_owner:'合成乙',suggested_phone:'19900000002'});
  check(()=>assert.equal(mismatchedIdentity.nodes.has('login-identity-current'),false));check(()=>assert.match(mismatchedIdentity.context.modalHtml,/移到 合成乙 · 19900000002/));
  check(()=>assert.match(mismatchedIdentity.context.modalHtml,/value="identity-a" disabled/));check(()=>assert.match(mismatchedIdentity.context.modalHtml,/平台手机号<\/dt><dd>19900000002/));
  mismatchedIdentity.nodes.get('login-identity-ack').checked=true;mismatchedIdentity.nodes.get('login-identity-phone').value='identity-a';const beforeWrongCard=mismatchedIdentity.calls.length;
  await mismatchedIdentity.nodes.get('login-identity-other').onclick();check(()=>assert.equal(mismatchedIdentity.calls.length,beforeWrongCard));check(()=>assert.match(mismatchedIdentity.nodes.get('login-identity-error').textContent,/不能绑定到这个号码/));
  let finishIdentitySave;mismatchedIdentity.setHandler(url=>url.endsWith('/confirm-identity')?new Promise(resolve=>{finishIdentitySave=resolve;}):Promise.resolve({}));
  const firstIdentitySave=mismatchedIdentity.nodes.get('login-identity-move').onclick();await mismatchedIdentity.nodes.get('login-identity-move').onclick();
  check(()=>assert.equal(mismatchedIdentity.calls.filter(call=>call.url.endsWith('/confirm-identity')).length,1));
  finishIdentitySave(confirmedIdentity('19900000002',{reported_phone:'19900000002'}));await firstIdentitySave;
  check(()=>assert.match(mismatchedIdentity.context.modalHtml,/授权已保存/));check(()=>assert.equal(mismatchedIdentity.nodes.get('modal-title').textContent,'本次目标：合成甲 · 19900000001 · 菜鸟'));mismatchedIdentity.context.closeModal();
  // A masked suffix or an untrusted recommendation cannot choose a family card.
  for(const evidence of [
    {status:'masked_consistent',reported_phone:'199****0001',can_move:false},
    {status:'masked_consistent',reported_phone:'199****0002',can_move:true,suggested_phone_id:'identity-b',suggested_phone:'19900000002'},
    {status:'unverified',reported_phone:'',can_move:true,suggested_phone_id:'identity-b',suggested_phone:'19900000009'},
    {status:'mismatch',reported_phone:'19900000002',can_move:true,suggested_phone_id:'identity-a',suggested_phone:'19900000001'},
  ]){
    const view=await identityView(evidence);check(()=>assert.equal(view.nodes.has('login-identity-move'),false));check(()=>assert.equal(view.calls.some(call=>call.url.endsWith('/confirm-identity')),false));view.context.closeModal();
  }
  const maskedMismatch=await identityView({status:'mismatch',reported_phone:'199****0002',can_move:false});
  check(()=>assert.equal(maskedMismatch.nodes.has('login-identity-current'),false));check(()=>assert.match(maskedMismatch.context.modalHtml,/value="identity-a" disabled/));check(()=>assert.doesNotMatch(maskedMismatch.context.modalHtml,/value="identity-b" disabled/));
  maskedMismatch.nodes.get('login-identity-ack').checked=true;maskedMismatch.nodes.get('login-identity-phone').value='identity-a';const maskedBefore=maskedMismatch.calls.length;await maskedMismatch.nodes.get('login-identity-other').onclick();
  check(()=>assert.equal(maskedMismatch.calls.length,maskedBefore));check(()=>assert.match(maskedMismatch.nodes.get('login-identity-error').textContent,/可见数字不一致/));maskedMismatch.context.closeModal();
  for(const [status,ack]of [['matched',false],['masked_consistent',true]]){
    const view=await identityView({status,reported_phone:status==='matched'?'19900000001':'199****0001'});view.nodes.get('login-identity-ack').checked=true;
    view.setHandler(async url=>url.endsWith('/confirm-identity')?confirmedIdentity():{});await view.nodes.get('login-identity-current').onclick();
    check(()=>assert.equal(view.calls.find(call=>call.url.endsWith('/confirm-identity')).body.acknowledge_unverified,ack));view.context.closeModal();
  }
  const retryIdentity=await identityView({});retryIdentity.nodes.get('login-identity-ack').checked=true;
  retryIdentity.setHandler(async()=>{throw new Error('合成绑定冲突，请重新选择');});await retryIdentity.nodes.get('login-identity-current').onclick();
  check(()=>assert.match(retryIdentity.nodes.get('login-identity-error').textContent,/合成绑定冲突/));check(()=>assert.equal(retryIdentity.nodes.get('login-identity-current').disabled,false));check(()=>assert.equal(retryIdentity.nodes.get('modal').open,true));
  retryIdentity.setHandler(async url=>url.endsWith('/confirm-identity')?confirmedIdentity():{});await retryIdentity.nodes.get('login-identity-current').onclick();check(()=>assert.match(retryIdentity.context.modalHtml,/授权已保存/));retryIdentity.context.closeModal();
  for(const wrong of [confirmedIdentity('19900000002'),{...confirmedIdentity(),provider:'jd'},{...confirmedIdentity(),source_account_id:'a-different-source'}, {...confirmedIdentity(),account_id:''}]){
    const view=await identityView({});view.nodes.get('login-identity-ack').checked=true;view.setHandler(async()=>wrong);await view.nodes.get('login-identity-current').onclick();
    check(()=>assert.equal(view.nodes.has('login-identity-error'),true));check(()=>assert.ok(view.nodes.get('login-identity-error').textContent));check(()=>assert.equal(view.nodes.has('login-complete-close'),false));view.context.closeModal();
  }
  const unsafeIdentity=await identityView({account_name:'<img src=x onerror=SYNTHETIC()>',reported_phone:'<script>SYNTHETIC</script>'});
  check(()=>assert.match(unsafeIdentity.context.modalHtml,/&lt;img src=x onerror=SYNTHETIC\(\)&gt;/));check(()=>assert.doesNotMatch(unsafeIdentity.context.modalHtml,/<img src=x|<script>/));unsafeIdentity.context.closeModal();

  const contextSuccess=makeContext(identityPhones.map(phone=>({...phone,connections:[]})));contextSuccess.context.state.providers=['cainiao'];contextSuccess.context.state.accounts=[identityAccount];contextSuccess.context.scrollY=870;contextSuccess.nodes.get('family-search').value='合成甲';
  await contextSuccess.click({action:'family-mode',mode:'attention'});let autoNavigations=0,oldLoads=0;
  contextSuccess.context.navigate=()=>{autoNavigations++;};contextSuccess.context.load=async()=>{oldLoads++;};contextSuccess.context.render=()=>{contextSuccess.nodes.get('family-search').value='SYNTHETIC_RENDER_RESET';contextSuccess.context.scrollY=0;};
  const confirmedSnapshot={accounts:[{...identityAccount,has_credentials:true,status:'ready'}],phones:identityPhones.map(phone=>({...phone,connections:[]})),parcels:[],providers:['cainiao']};
  contextSuccess.setHandler(async url=>url.endsWith('/qr')?legacyStart:url.endsWith('/poll')?{status:'confirmed',provider:'cainiao',account_id:'identity-source',login_identity:{status:'matched',target_phone:'19900000001',reported_phone:'19900000001'}}:confirmedSnapshot);
  await contextSuccess.UI.qrLogin(identityAccount);await new Promise(resolve=>setImmediate(resolve));
  check(()=>assert.equal(contextSuccess.context.state,confirmedSnapshot));check(()=>assert.equal(contextSuccess.nodes.get('family-search').value,'合成甲'));check(()=>assert.equal(contextSuccess.context.scrollY,870));check(()=>assert.equal(contextSuccess.context.currentView,'family'));
  check(()=>assert.equal(contextSuccess.nodes.get('family-mode-attention').attributes['aria-pressed'],'true'));check(()=>assert.equal(autoNavigations,0));check(()=>assert.equal(oldLoads,0));
  await contextSuccess.advance(60000);check(()=>assert.equal(contextSuccess.nodes.get('modal').open,true));check(()=>assert.equal(contextSuccess.calls.filter(call=>call.url==='/api/dashboard').length,1));
  contextSuccess.nodes.get('login-complete-close').onclick();check(()=>assert.equal(contextSuccess.context.scrollY,870));check(()=>assert.equal(contextSuccess.nodes.get('family-search').value,'合成甲'));

  const staleDashboard=makeContext(identityPhones.map(phone=>({...phone,connections:[]})));staleDashboard.context.state.accounts=[identityAccount];let finishOldDashboard;
  staleDashboard.setHandler(url=>url.endsWith('/qr')?Promise.resolve(legacyStart):url.endsWith('/poll')?Promise.resolve({status:'confirmed'}):new Promise(resolve=>{finishOldDashboard=resolve;}));
  await staleDashboard.UI.qrLogin(identityAccount);const oldDashboardSignal=staleDashboard.calls.at(-1).signal;
  staleDashboard.nodes.get('family-search').value='合成乙';staleDashboard.context.scrollY=315;
  staleDashboard.setHandler(async url=>url.endsWith('/qr')?{...legacyStart,challenge_id:'synthetic-next-family'}:{status:'pending'});await staleDashboard.UI.qrLogin({...identityAccount,id:'identity-second',phone_id:'identity-b'});
  const nextModal=staleDashboard.context.modalHtml,nextState=staleDashboard.context.state;finishOldDashboard(confirmedSnapshot);await new Promise(resolve=>setImmediate(resolve));
  check(()=>assert.equal(oldDashboardSignal.aborted,true));check(()=>assert.equal(staleDashboard.context.state,nextState));check(()=>assert.equal(staleDashboard.context.modalHtml,nextModal));check(()=>assert.equal(staleDashboard.nodes.get('family-search').value,'合成乙'));check(()=>assert.equal(staleDashboard.context.scrollY,315));staleDashboard.context.closeModal();
  const staleConfirm=await identityView({});staleConfirm.nodes.get('login-identity-ack').checked=true;let finishStaleConfirm;
  staleConfirm.setHandler(()=>new Promise(resolve=>{finishStaleConfirm=resolve;}));const pendingIdentity=staleConfirm.nodes.get('login-identity-current').onclick(),confirmSignal=staleConfirm.calls.at(-1).signal;
  staleConfirm.setHandler(async url=>url.endsWith('/qr')?{...legacyStart,challenge_id:'synthetic-replacement'}:{status:'pending'});await staleConfirm.UI.qrLogin({...identityAccount,id:'identity-second',phone_id:'identity-b'});const replacementModal=staleConfirm.context.modalHtml;
  finishStaleConfirm(confirmedIdentity());await pendingIdentity;check(()=>assert.equal(confirmSignal.aborted,true));check(()=>assert.equal(staleConfirm.context.modalHtml,replacementModal));check(()=>assert.equal(staleConfirm.calls.filter(call=>call.url==='/api/dashboard').length,0));staleConfirm.context.closeModal();
  const closedConfirm=await identityView({});closedConfirm.nodes.get('login-identity-ack').checked=true;let finishClosedConfirm;closedConfirm.setHandler(()=>new Promise(resolve=>{finishClosedConfirm=resolve;}));const closedPending=closedConfirm.nodes.get('login-identity-current').onclick();
  closedConfirm.context.closeModal();finishClosedConfirm(confirmedIdentity());await closedPending;check(()=>assert.equal(closedConfirm.nodes.get('modal').open,false));check(()=>assert.equal(closedConfirm.calls.filter(call=>call.url==='/api/dashboard').length,0));
  // Browser-backed JD and PDD use the same review step and discard typed OTPs.
  for(const provider of ['jd','pdd']){
    const view=makeContext(identityPhones.map(phone=>({...phone,connections:[]}))),account={...identityAccount,provider};
    view.setHandler(async url=>url.endsWith('/browser')?startResult:url.endsWith('/poll')?{...identityResult({}),provider}:{});
    await view.UI.browserLogin(account);view.nodes.get('browser-input-text').value='SYNTHETIC_OTP_NOT_SAVED';const oldBrowserInput=view.nodes.get('browser-input-text');await view.flushTimers();
    check(()=>assert.equal(oldBrowserInput.value,''));check(()=>assert.match(view.context.modalHtml,/保存前核对/));check(()=>assert.equal(view.nodes.get('modal-title').textContent,`本次目标：合成甲 · 19900000001 · ${provider==='jd'?'京东':'拼多多'}`));
    check(()=>assert.equal(view.calls.some(call=>call.url.endsWith('/confirm-identity')),false));check(()=>assert.equal(view.timerCount(),0));view.context.closeModal();
  }
  const mismatchedPoll=makeContext(identityPhones.map(phone=>({...phone,connections:[]})));mismatchedPoll.setHandler(async url=>url.endsWith('/qr')?legacyStart:{...identityResult({}),account_id:'wrong-source'});await mismatchedPoll.UI.qrLogin(identityAccount);
  check(()=>assert.equal(mismatchedPoll.nodes.has('login-identity-current'),false));check(()=>assert.match(mismatchedPoll.nodes.get('qr-status').textContent,/账号与本次目标不一致/));mismatchedPoll.context.closeModal();
  const smsIdentity=makeContext(identityPhones.map(phone=>({...phone,connections:[]})));smsIdentity.context.state.accounts=[{...identityAccount,provider:'fengchao'}];
  smsIdentity.setHandler(async url=>url.endsWith('/sms')&&url.startsWith('/api/accounts/')?{status:'code_sent',challenge_id:'synthetic-fc-identity'}:url.startsWith('/api/auth/')?{status:'confirmed',ok:true,account_id:'identity-source',provider:'fengchao',login_identity:{status:'matched',target_phone:'19900000001',reported_phone:'19900000001'}}:{});
  smsIdentity.UI.smsLogin({...identityAccount,provider:'fengchao'});await smsIdentity.nodes.get('family-sms-phone-form').onsubmit({preventDefault(){}});smsIdentity.nodes.get('family-sms-code').value='123456';await smsIdentity.nodes.get('family-sms-code-form').onsubmit({preventDefault(){}});
  check(()=>assert.match(smsIdentity.nodes.get('family-sms-identity').innerHTML,/平台手机号<\/dt><dd>19900000001/));check(()=>assert.equal(smsIdentity.intervalCount(),0));await smsIdentity.advance(60000);check(()=>assert.equal(smsIdentity.nodes.get('modal').open,true));check(()=>assert.equal(smsIdentity.nodes.get('family-sms-code').value,''));smsIdentity.context.closeModal();
  // Closing launch or replacing its dialog must also block a late dashboard GET.
  const staleLaunch=makeContext(identityPhones.map(phone=>({...phone,connections:[]})));let finishLaunchRead;staleLaunch.setHandler(()=>new Promise(resolve=>{finishLaunchRead=resolve;}));const launchRead=staleLaunch.UI.startFamilySms('identity-a'),launchSignal=staleLaunch.calls[0].signal;
  staleLaunch.context.modal('合成其他窗口','<p>保持这个窗口</p>');finishLaunchRead(confirmedSnapshot);await launchRead;check(()=>assert.equal(launchSignal.aborted,true));check(()=>assert.equal(staleLaunch.context.modalTitle,'合成其他窗口'));check(()=>assert.equal(staleLaunch.context.state.accounts.length,0));staleLaunch.context.closeModal();

  const privacyPhone={id:'synthetic-privacy-phone',phone:'19900000001',owner:'合成家人',connections:[]};
  const privacy=makeContext([privacyPhone]);privacy.context.state.accounts=[{id:'synthetic-privacy-account',phone:'199****0001',phone_full:'19900000001',phone_id:privacyPhone.id,provider:'fengchao',enabled:true,status:'not_connected'}];
  check(()=>assert.equal(privacy.UI.phonesVisible(),true));privacy.UI.renderPhones();
  check(()=>assert.match(privacy.nodes.get('phone-list').innerHTML,/data-phone-full="19900000001"[^>]*>19900000001/));
  check(()=>assert.match(privacy.context.parcelCard(sampleParcel({...recipientPhone})),/>19900000001<\/span>/));
  check(()=>assert.match(privacy.context.parcelCard(sampleParcel({...recipientPhone,phone_display_kind:'account'})),/>账号 19900000001<\/span>/));
  check(()=>assert.match(privacy.context.parcelCard(sampleParcel({...recipientPhone,phone_display_kind:'account'})),/不代表实际收件人/));
  check(()=>assert.match(privacy.context.parcelCard(sampleParcel({...recipientPhone,phone_display_kind:'platform'})),/平台仅提供脱敏号码[^>]*>199\*\*\*\*0001/));
  privacy.UI.smsLogin(privacy.context.state.accounts[0]);
  const numberInput=privacy.nodes.get('family-sms-phone'),otpInput=privacy.nodes.get('family-sms-code'),cleanup=privacy.context.modalCleanup;
  numberInput.value='19900000001';otpInput.value='123456';
  const privacyCalls=privacy.calls.length,privacyTimers=privacy.timerCount(),privacyIntervals=privacy.intervalCount();
  await privacy.click({action:'toggle-phone-visibility'});
  check(()=>assert.equal(privacy.UI.phonesVisible(),false));
  check(()=>assert.equal(numberInput.value,'19900000001'));check(()=>assert.equal(otpInput.value,'123456'));
  check(()=>assert.equal(privacy.context.modalCleanup,cleanup));check(()=>assert.equal(privacy.nodes.get('modal').open,true));
  check(()=>assert.equal(privacy.calls.length,privacyCalls));check(()=>assert.equal(privacy.timerCount(),privacyTimers));check(()=>assert.equal(privacy.intervalCount(),privacyIntervals));
  check(()=>assert.equal(privacy.nodes.get('phone-visibility')['aria-pressed'],'false'));check(()=>assert.equal(privacy.nodes.get('modal-phone-visibility')['aria-label'],'显示手机号'));
  check(()=>assert.ok([...privacy.nodes.values()].some(node=>node.hasAttribute('data-phone')&&node.textContent==='199****0001')));
  check(()=>assert.ok(privacy.storageWrites.every(write=>write.key==='family-parcel-phone-visible'&&['true','false'].includes(write.value))));
  privacy.UI.renderPhones();check(()=>assert.match(privacy.nodes.get('phone-list').innerHTML,/title="完整号码来自已授权家庭资料">199\*\*\*\*0001/));
  check(()=>assert.match(privacy.context.parcelCard(sampleParcel({...recipientPhone})),/>199\*\*\*\*0001<\/span>/));
  await privacy.click({action:'toggle-phone-visibility'});check(()=>assert.equal(otpInput.value,'123456'));check(()=>assert.equal(numberInput.value,'19900000001'));
  check(()=>assert.ok([...privacy.nodes.values()].some(node=>node.hasAttribute('data-phone')&&node.textContent==='19900000001')));
  privacy.context.closeModal();check(()=>assert.equal(otpInput.value,''));
  const restored=makeContext([], {preference:false});check(()=>assert.equal(restored.UI.phonesVisible(),false));
  const blocked=makeContext([], {storage:{getItem(){throw new Error('synthetic_storage_unavailable');},setItem(){throw new Error('synthetic_storage_unavailable');}}});
  check(()=>assert.equal(blocked.UI.phonesVisible(),true));blocked.UI.togglePhoneVisibility();check(()=>assert.equal(blocked.UI.phonesVisible(),false));
  check(()=>assert.equal(blocked.calls.length,0));
  const escapedPrivacy=privacy.UI.phoneMarkup({phone:'<img src=x onerror="synthetic()">',phone_display_kind:'platform'});
  check(()=>assert.match(escapedPrivacy,/&lt;img src=x onerror=&quot;synthetic\(\)&quot;&gt;/));check(()=>assert.doesNotMatch(escapedPrivacy,/<img/));

  const release={schema_version:1,package_id:'com.familyparcel.app',version_code:1,version_name:'0.1.0',notes:'合成升级说明\n取件清单与地点归一',download_url:'https://synthetic.invalid/not-the-release.apk'};
  const releaseUi=makeContext([]);releaseUi.setFrameHandler(async()=>({ok:true,status:200,json:async()=>release}));
  await releaseUi.UI.loadAndroidRelease();
  check(()=>assert.equal(releaseUi.nodes.get('android-release-version').textContent,'版本 0.1.0'));
  check(()=>assert.equal(releaseUi.nodes.get('android-release-notes').textContent,release.notes));
  check(()=>assert.equal(releaseUi.nodes.get('android-download').href,'/api/mobile-release/apk'));
  check(()=>assert.equal(releaseUi.nodes.get('android-download')['aria-disabled'],'false'));
  check(()=>assert.equal(releaseUi.nodes.get('android-download').hasAttribute('tabindex'),false));
  check(()=>assert.equal(releaseUi.frameCalls[0].url,'/api/mobile-release'));
  check(()=>assert.equal(releaseUi.frameCalls[0].options.credentials,'same-origin'));
  check(()=>assert.equal(releaseUi.frameCalls[0].options.cache,'no-store'));
  check(()=>assert.equal(releaseUi.calls.length,0));
  releaseUi.setFrameHandler(async()=>({ok:true,status:200,json:async()=>({...release,version_name:'<img src=x>',notes:'<script>synthetic()</script>'})}));
  await releaseUi.UI.loadAndroidRelease();
  check(()=>assert.equal(releaseUi.nodes.get('android-release-version').textContent,'版本 <img src=x>'));
  check(()=>assert.equal(releaseUi.nodes.get('android-release-version').innerHTML,''));
  check(()=>assert.equal(releaseUi.nodes.get('android-release-notes').innerHTML,''));
  check(()=>assert.equal(releaseUi.nodes.get('android-release-notes').textContent,'<script>synthetic()</script>'));
  releaseUi.setFrameHandler(async()=>({ok:false,status:503,json:async()=>{throw new Error('must_not_read_503_body');}}));
  await releaseUi.UI.loadAndroidRelease();
  check(()=>assert.match(releaseUi.nodes.get('android-release-status').textContent,/尚未发布/));
  check(()=>assert.equal(releaseUi.nodes.get('android-release-version').textContent,''));
  check(()=>assert.equal(releaseUi.nodes.get('android-release-notes').textContent,''));
  check(()=>assert.equal(releaseUi.nodes.get('android-release-notes').classList.contains('hidden'),true));
  check(()=>assert.equal(releaseUi.nodes.get('android-download').hasAttribute('href'),false));
  check(()=>assert.equal(releaseUi.nodes.get('android-download')['aria-disabled'],'true'));
  check(()=>assert.equal(releaseUi.nodes.get('android-download').tabindex,'-1'));
  check(()=>assert.equal(releaseUi.toasts.length,0));
  for(const invalid of [{...release,schema_version:2},{...release,package_id:'synthetic.other.app'},{...release,version_code:true},{...release,version_name:''},{}]){
    releaseUi.setFrameHandler(async()=>({ok:true,status:200,json:async()=>invalid}));await releaseUi.UI.loadAndroidRelease();
    check(()=>assert.equal(releaseUi.nodes.get('android-download').hasAttribute('href'),false));
    check(()=>assert.match(releaseUi.nodes.get('android-release-status').textContent,/暂未取得/));
  }
  for(const failure of [401,500,'network','json']){
    const failedRelease=makeContext([]);failedRelease.UI.smsLogin({id:'synthetic-release-otp',provider:'fengchao',phone:'19900000001'});
    const cleanup=failedRelease.context.modalCleanup,otp=failedRelease.nodes.get('family-sms-code');otp.value='123456';
    failedRelease.setFrameHandler(async()=>{if(failure==='network')throw new Error('synthetic_network');return {ok:failure==='json',status:typeof failure==='number'?failure:200,json:async()=>{throw new Error('synthetic_json');}};});
    await failedRelease.UI.loadAndroidRelease();
    check(()=>assert.equal(failedRelease.context.modalCleanup,cleanup));check(()=>assert.equal(failedRelease.nodes.get('modal').open,true));
    check(()=>assert.equal(otp.value,'123456'));check(()=>assert.equal(failedRelease.calls.length,0));
    check(()=>assert.equal(failedRelease.toasts.length,0));check(()=>assert.equal(failedRelease.nodes.get('android-download').hasAttribute('href'),false));
    failedRelease.context.closeModal();
  }
  const staleRelease=makeContext([]);let resolveOldRelease;
  staleRelease.setFrameHandler(()=>new Promise(resolve=>{resolveOldRelease=resolve;}));const oldRelease=staleRelease.UI.loadAndroidRelease();
  staleRelease.setFrameHandler(async()=>({ok:false,status:503}));await staleRelease.UI.loadAndroidRelease();
  resolveOldRelease({ok:true,status:200,json:async()=>release});await oldRelease;
  check(()=>assert.match(staleRelease.nodes.get('android-release-status').textContent,/尚未发布/));
  check(()=>assert.equal(staleRelease.nodes.get('android-download').hasAttribute('href'),false));
  const staleReleaseBody=makeContext([]);let resolveOldBody;
  staleReleaseBody.setFrameHandler(async()=>({ok:true,status:200,json:()=>new Promise(resolve=>{resolveOldBody=resolve;})}));
  const oldBody=staleReleaseBody.UI.loadAndroidRelease();await new Promise(resolve=>setImmediate(resolve));
  staleReleaseBody.setFrameHandler(async()=>({ok:true,status:200,json:async()=>({...release,version_code:2,version_name:'0.2.0'})}));await staleReleaseBody.UI.loadAndroidRelease();
  resolveOldBody(release);await oldBody;check(()=>assert.equal(staleReleaseBody.nodes.get('android-release-version').textContent,'版本 0.2.0'));
  const releaseBoot=makeContext([]);releaseBoot.context.$=selector=>releaseBoot.nodes.get(selector.slice(1));
  releaseBoot.setFrameHandler(async()=>({ok:false,status:503}));
  vm.runInContext(appSource.slice(appSource.indexOf('async function boot('),appSource.indexOf('async function load(')),releaseBoot.context);
  await releaseBoot.context.boot();await new Promise(resolve=>setImmediate(resolve));
  check(()=>assert.equal(releaseBoot.nodes.get('application').classList.contains('hidden'),false));
  check(()=>assert.equal(releaseBoot.nodes.get('login-screen').classList.contains('hidden'),true));
  check(()=>assert.equal(releaseBoot.frameCalls.length,1));check(()=>assert.match(releaseBoot.nodes.get('android-release-status').textContent,/尚未发布/));
  check(()=>assert.deepEqual(releaseBoot.calls.map(call=>call.url),['/api/local-session']));

  // v0.2.2: query scope is distinct from physical pickup evidence and login state.
  const typed=(kind,reason=kind)=>({kind,label:({ready:'查询正常',partial:'部分记录',upstream:'查询失败',auth:'需重新登录',verification:'需要验证'})[kind]||kind,tone:kind==='ready'?'success':kind==='auth'?'danger':'warning',reason,action:kind==='partial'?'保留登录，稍后刷新。':'按真实查询状态处理。'});
  const healthAccounts=[{id:'safe-fc',phone_id:'safe-phone',provider:'fengchao',enabled:true,has_credentials:true,status:'ready',last_attempt:'2026-10-23T10:01:00+08:00',last_success:'2026-10-23T10:01:00+08:00',query_health:typed('ready','亲友查询范围由平台决定。')},{id:'partial-pdd',phone_id:'safe-phone',provider:'pdd',enabled:true,has_credentials:true,status:'partial',login_state:{kind:'authenticated'},query_health:typed('partial','分页还没结束，部分物流详情暂未取得。')},{id:'failed-jd',phone_id:'failed-phone',provider:'jd',enabled:true,has_credentials:true,status:'upstream',query_health:typed('upstream','平台本次未返回可用结果，旧数据保留。')}];
  for(const account of healthAccounts)check(()=>assert.equal(L.queryHealth(account).kind,account.query_health.kind));
  check(()=>assert.equal(L.queryIssues(healthAccounts).length,2));
  check(()=>assert.equal(L.queryIssues([healthAccounts[0]]).length,0));
  check(()=>assert.equal(L.queryIssues([{enabled:true,status:'not_connected',has_credentials:false}]).length,0));
  check(()=>assert.equal(L.queryHealth({enabled:true,has_credentials:true,status:'strange'}).kind,'unknown'));
  check(()=>assert.equal(L.queryHealth({enabled:true,has_credentials:true,status:'upstream_error'}).kind,'upstream'));
  check(()=>assert.equal(L.queryHealth({enabled:true,has_credentials:true,status:'auth_expired'}).kind,'auth'));
  check(()=>assert.equal(L.queryHealth({enabled:true,has_credentials:true,status:'verification_required'}).kind,'verification'));
  check(()=>assert.equal(L.queryHealth({...healthAccounts[0],query_health:{kind:'ready',label:'x',reason:'x',action:'x',tone:'injected'}}).tone,'success'));
  // Authentication remains distinct, but genuine query failures are visible on each phone card.
  const queryPhones=[{id:'query-fail-phone',owner:'合成查询失败',phone:'19900000011'},{id:'query-empty-phone',owner:'合成近期无单',phone:'19900000012'},{id:'query-partial-phone',owner:'合成历史保留',phone:'19900000013'}];
  const loginPositive={kind:'authenticated',label:'已登录',tone:'success'};
  const queryRows=[{id:'query-fail',phone_id:queryPhones[0].id,provider:'jd',label:'合成京东账号',enabled:true,has_credentials:true,status:'schema',login_state:loginPositive,query_health:typed('invalid_response','合成订单响应结构缺失，已有记录保留。'),last_attempt:'2026-10-25T01:00:00+08:00'}, {id:'query-empty',phone_id:queryPhones[1].id,provider:'jd',enabled:true,has_credentials:true,status:'ready',login_state:loginPositive,query_health:typed('ready','官方本轮确认近三个月无订单。')}, {id:'query-partial',phone_id:queryPhones[2].id,provider:'jd',enabled:true,has_credentials:true,status:'partial',login_state:loginPositive,query_health:typed('partial','官方确认近期无订单，已有历史继续保留。')}];
  for(const [status,kind]of [['schema','invalid_response'],['upstream_error','upstream'],['network_error','network'],['rate_limited','rate_limit'],['strange','unknown']]){const record={...queryRows[0],status,query_health:typed(kind)};check(()=>assert.equal(L.familyQueryFailures([record]).length,1));check(()=>assert.equal(L.loginState(record).kind,'authenticated'));check(()=>assert.equal(L.filterFamilyByConnection(queryPhones,[record],'attention').length,1));}
  check(()=>assert.equal(L.familyQueryLabel([{...queryRows[0],provider:'fengchao'}]),'包裹查询失败'));
  check(()=>assert.equal(L.familyQueryFailures(queryRows).length,1));check(()=>assert.equal(L.familyQueryFailures([{...queryRows[0],enabled:false}]).length,0));check(()=>assert.equal(L.familyQueryLabel([queryRows[0],{...queryRows[0],id:'another'}]),'2 个账号查询异常'));
  const queryFamily=makeContext(queryPhones);queryFamily.context.state.accounts=queryRows;queryFamily.context.state.providers=['jd'];queryFamily.UI.renderPhones();const queryFamilyHtml=queryFamily.nodes.get('phone-list').innerHTML;
  check(()=>assert.equal((queryFamilyHtml.match(/class="family-query-problem"/g)||[]).length,1));check(()=>assert.match(queryFamilyHtml,/京东 · 订单查询失败/));check(()=>assert.match(queryFamilyHtml,/>已登录</));check(()=>assert.doesNotMatch(queryFamilyHtml,/官方本轮确认|合成订单响应结构缺失/));
  await queryFamily.click({action:'family-query-problems',phoneId:queryPhones[0].id,provider:'jd'});check(()=>assert.match(queryFamily.context.modalHtml,/合成订单响应结构缺失/));check(()=>assert.match(queryFamily.context.modalHtml,/最近|尝试/));check(()=>assert.match(queryFamily.context.modalHtml,/重试此账号查询/));check(()=>assert.doesNotMatch(queryFamily.context.modalHtml,/重新登录此账号|完成官方验证/));check(()=>assert.equal(queryFamily.calls.length,0));
  await queryFamily.click({action:'family-mode',mode:'attention'});check(()=>assert.equal(queryFamily.nodes.get('family-visible-count').textContent,'显示 1 / 3 个号码'));
  queryFamily.context.state.accounts[0]={...queryRows[0],status:'network',login_state:{kind:'verification'},query_health:typed('network')};await queryFamily.click({action:'family-query-problems',phoneId:queryPhones[0].id,provider:'jd'});check(()=>assert.match(queryFamily.context.modalHtml,/完成官方验证/));check(()=>assert.doesNotMatch(queryFamily.context.modalHtml,/重试此账号查询/));
  const safeParcel=sampleParcel({id:'safe-code',status:'pending',pickup_code:'12345678',title:'合成完整商品标题，不因双列省略任何内容',tracking_number_complete:true,needs_review:true,absent:false,manual_collected:false,pickup_code_needs_review:false,manual_override_needs_review:false,status_conflict:false,owner_conflict:false,carrier_conflict:false,pickup_code_conflict:false,sources:[{provider:'fengchao',account_id:'safe-fc',status:'pending',health:'ready',absent:false},{provider:'pdd',account_id:'partial-pdd',status:'pending',health:'partial',absent:false}],pickup_code_sources:[{provider:'fengchao',account_id:'safe-fc',status:'pending',health:'ready',absent:false,pickup_code:'12345678',eligible:true}]});
  check(()=>assert.equal(L.pickupSourceAssessment(safeParcel,healthAccounts).sourceOnly,true));
  const originalSafe=JSON.stringify(safeParcel);
  for(const flag of ['status_conflict','owner_conflict','carrier_conflict','pickup_code_conflict','manual_override_needs_review','pickup_code_needs_review','absent','manual_collected'])check(()=>assert.equal(L.pickupSourceAssessment({...safeParcel,[flag]:true},healthAccounts).sourceOnly,false));
  for(const key of ['status_conflict','owner_conflict','carrier_conflict','pickup_code_conflict','manual_override_needs_review','tracking_number_complete','pickup_code_needs_review','absent','manual_collected']){const missing={...safeParcel};delete missing[key];check(()=>assert.equal(L.pickupSourceAssessment(missing,healthAccounts).sourceOnly,false));}
  for(const update of [{eligible:false},{health:'partial'},{status:'collected'},{absent:true},{pickup_code:'DIFFERENT'},{provider:'pdd'},{account_id:'unmapped'}])check(()=>assert.equal(L.pickupSourceAssessment({...safeParcel,pickup_code_sources:[{...safeParcel.pickup_code_sources[0],...update}]},healthAccounts).sourceOnly,false));
  check(()=>assert.equal(L.pickupSourceAssessment({...safeParcel,sources:[...safeParcel.sources,{account_id:'failed-jd'}]},healthAccounts).sourceOnly,false));
  check(()=>assert.equal(L.pickupSourceAssessment(safeParcel,healthAccounts.map(account=>account.id==='safe-fc'?{...account,enabled:false}:account)).sourceOnly,false));
  check(()=>assert.equal(L.pickupSourceAssessment(safeParcel,healthAccounts.map(account=>account.id==='safe-fc'?{...account,has_credentials:false}:account)).sourceOnly,false));
  check(()=>assert.equal(JSON.stringify(safeParcel),originalSafe));
  check(()=>assert.equal(L.pickupSourceAssessment({...safeParcel,sources:safeParcel.sources.map(source=>({...source,absent:null}))},healthAccounts).sourceOnly,false));
  const clearView=makeContext([{id:'safe-phone',owner:'合成甲',phone:'19900000001'},{id:'failed-phone',owner:'合成乙',phone:'19900000002'},{id:'empty-phone',owner:'合成丙',phone:'19900000003'}]);clearView.context.state.accounts=healthAccounts;clearView.context.state.parcels=[safeParcel];clearView.context.state.providers=['fengchao','pdd','jd'];
  clearView.UI.renderPhones();const readableFamily=clearView.nodes.get('phone-list').innerHTML;
  check(()=>assert.doesNotMatch(readableFamily,/分页还没结束|平台本次未返回|query-health-detail|family-query-reasons/));check(()=>assert.match(readableFamily,/已登录/));
  check(()=>assert.doesNotMatch(readableFamily,/重新授权|来源查询不完整或需核对/));
  check(()=>assert.equal(clearView.nodes.get('family-visible-count').textContent,'显示 3 / 3 个号码'));
  await clearView.click({action:'family-mode',mode:'connected'});check(()=>assert.equal(clearView.nodes.get('family-visible-count').textContent,'显示 1 / 3 个号码'));
  await clearView.click({action:'family-mode',mode:'attention'});check(()=>assert.equal(clearView.nodes.get('family-visible-count').textContent,'显示 1 / 3 个号码'));
  clearView.nodes.get('family-search').value='合成乙';clearView.nodes.get('family-search').oninput();check(()=>assert.equal(clearView.nodes.get('family-visible-count').textContent,'显示 1 / 3 个号码'));
  clearView.UI.showQueryIssues();check(()=>assert.match(clearView.context.modalHtml,/分页还没结束/));check(()=>assert.doesNotMatch(clearView.context.modalHtml,/亲友查询范围由平台决定/));
  clearView.UI.manageFamilyAccount('partial-pdd');check(()=>assert.match(clearView.context.modalHtml,/>已登录</));check(()=>assert.doesNotMatch(clearView.context.modalHtml,/分页还没结束|query-health-detail/));
  await clearView.click({action:'account-query-record',id:'partial-pdd'});check(()=>assert.match(clearView.context.modalHtml,/分页还没结束/));check(()=>assert.match(clearView.context.modalHtml,/尝试.*成功/));check(()=>assert.equal(clearView.calls.length,0));
  const compoundView=makeContext([]);compoundView.context.state.accounts=[compoundAccount,retiredAccount];compoundView.context.state.parcels=[compoundRecord];
  const compoundHtml=compoundView.UI.pickupHomeCard(compoundRecord);check(()=>assert.match(compoundHtml,/当前取件码已核对 · 其他收件清单仅首屏/));check(()=>assert.doesNotMatch(compoundHtml,/丰巢当前|详情待补齐/));
  const compoundRiskHtml=compoundView.UI.pickupHomeCard({...compoundRecord,pickup_code_conflict:true});check(()=>assert.doesNotMatch(compoundRiskHtml,/当前取件码已核对/));check(()=>assert.match(compoundRiskHtml,/多个来源取件码不一致/));check(()=>assert.equal(compoundView.calls.length,0));
  const safeHome=clearView.UI.pickupHomeCard(safeParcel);check(()=>assert.match(safeHome,/当前取件码已核对 · 其他查询范围未查全/));check(()=>assert.doesNotMatch(safeHome,/需要核对|data-action="collected"|pickup-home-actions/));
  check(()=>assert.match(safeHome,/<button type="button" data-action="copy-pickup-code"[^>]*aria-label="复制取件码"/));
  check(()=>assert.match(safeHome,/合成完整商品标题，不因双列省略任何内容/));
  for(const [flag,message]of [['pickup_code_conflict','多个来源取件码不一致'],['status_conflict','取件状态来源不一致'],['owner_conflict','收件归属待核对'],['carrier_conflict','承运信息有冲突']])check(()=>assert.ok(clearView.UI.pickupHomeCard({...safeParcel,[flag]:true}).includes(message)));
  clearView.UI.detail(safeParcel.id,undefined,{autoTrace:false});check(()=>assert.match(clearView.context.modalHtml,/当前取件码已核对/));check(()=>assert.doesNotMatch(clearView.context.modalHtml,/来源状态或同步结果需要核对/));check(()=>assert.match(clearView.context.modalHtml,/确认已取 · 手工标记/));
  clearView.UI.showParcelSources(safeParcel.id);check(()=>assert.match(clearView.context.modalHtml,/分页还没结束/));check(()=>assert.match(clearView.context.modalHtml,/亲友查询范围由平台决定/));check(()=>assert.equal(clearView.calls.length,0));
  clearView.UI.renderRefreshStatus({accounts:[healthAccounts[0]],refresh:{state:'idle'}});check(()=>assert.equal(clearView.nodes.get('pickup-account-issue').classList.contains('hidden'),true));
  clearView.UI.renderRefreshStatus({accounts:healthAccounts,refresh:{state:'idle'}});check(()=>assert.equal(clearView.nodes.get('pickup-account-issue').classList.contains('hidden'),true));
  for(const preference of ['single','double','auto'])check(()=>assert.equal(L.readPickupLayout({getItem:()=>preference}),preference));
  check(()=>assert.equal(L.readPickupLayout({getItem:()=> 'other'}),'auto'));check(()=>assert.equal(L.readPickupLayout({getItem(){throw Error('synthetic blocked');}}),'auto'));
  check(()=>assert.equal(L.effectivePickupLayout('auto',360,16).mode,'double'));check(()=>assert.equal(L.effectivePickupLayout('auto',1440,16).mode,'auto'));check(()=>assert.equal(L.effectivePickupLayout('single',360,16).mode,'single'));check(()=>assert.equal(L.effectivePickupLayout('double',320,16).mode,'single'));check(()=>assert.equal(L.effectivePickupLayout('double',360,20.8).mode,'single'));
  check(()=>assert.match(L.effectivePickupLayout('auto',360,20.8).note,/文字已放大/));
  clearView.context.innerWidth=360;clearView.context.getComputedStyle=()=>({fontSize:'16px'});clearView.UI.applyPickupLayout();check(()=>assert.equal(clearView.nodes.get('pickup-list').dataset.layout,'double'));
  clearView.nodes.get('pickup-layout').value='single';clearView.nodes.get('pickup-layout').onchange();check(()=>assert.equal(clearView.nodes.get('pickup-list').dataset.layout,'single'));check(()=>assert.equal(clearView.stored.get('family-parcel-pickup-layout'),'single'));
  check(()=>assert.equal(clearView.calls.length,0));
  const manualDetail=makeContext([]);manualDetail.context.state.parcels=[safeParcel];manualDetail.context.$=selector=>manualDetail.nodes.get(selector.slice(1));vm.runInContext(appSource.slice(appSource.indexOf("document.addEventListener('click',async e=>"),appSource.indexOf("$('#login-form').onsubmit")),manualDetail.context);manualDetail.UI.detail(safeParcel.id,undefined,{autoTrace:false});await manualDetail.click({action:'collected',id:safeParcel.id});check(()=>assert.equal(manualDetail.nodes.get('modal').open,false));check(()=>assert.equal(manualDetail.calls.length,1));check(()=>assert.equal(manualDetail.calls[0].method,'PATCH'));check(()=>assert.equal(manualDetail.calls[0].body.collected,true));
  const clarity=fs.readFileSync(path.resolve(__dirname,'../app/static/clarity.css'),'utf8');check(()=>assert.match(clarity,/-webkit-line-clamp:unset/));check(()=>assert.match(clarity,/family-platform-grid[^}]*repeat\(2/));check(()=>assert.match(indexSource,/id="pickup-layout"/));
  const manualNameA='合成门口驿站',manualNameB='合成菜鸟驿站',manualNameC='合成其他自提点',manualGroupId='a'.repeat(32);
  const manualPlaces=[{name:manualNameA,current_count:2,total_count:4,group_id:'',providers:['cainiao']},{name:manualNameB,current_count:1,total_count:3,group_id:'',providers:['pdd']},{name:manualNameC,current_count:0,total_count:1,group_id:'',providers:[]}];
  const createPlaces=makeContext([]),placesBefore=JSON.stringify(manualPlaces);
  createPlaces.setHandler(async url=>url==='/api/place-aliases'?{groups:[],places:manualPlaces}:url==='/api/settings'?{access_mode:'trusted_lan'}:{});
  await createPlaces.UI.managePickupPlaces(manualNameA);
  check(()=>assert.equal(createPlaces.calls.length,2));check(()=>assert.equal(createPlaces.nodes.get('place-alias-choice-0').checked,true));check(()=>assert.equal(createPlaces.nodes.get('place-display-name').value,manualNameA));
  check(()=>assert.match(createPlaces.context.modalHtml,/已取和历史保留原名/));check(()=>assert.match(createPlaces.context.modalHtml,/只勾选确实同一取件点/));
  createPlaces.nodes.get('place-alias-choice-1').checked=true;createPlaces.nodes.get('place-alias-choice-1').onchange();check(()=>assert.equal(createPlaces.nodes.get('place-choice-count').textContent,'已选 2 个原名'));
  createPlaces.nodes.get('place-name-search').value=manualNameB;createPlaces.nodes.get('place-name-search').oninput();check(()=>assert.equal(createPlaces.nodes.get('place-option-0').classList.contains('hidden'),true));check(()=>assert.equal(createPlaces.nodes.get('place-alias-choice-0').checked,true));check(()=>assert.equal(createPlaces.calls.length,2));
  createPlaces.nodes.get('place-display-name').value=' 合成统一取件站 ';await createPlaces.nodes.get('place-alias-form').onsubmit({preventDefault(){}});
  check(()=>assert.equal(createPlaces.calls.at(-1).url,'/api/place-aliases'));check(()=>assert.equal(createPlaces.calls.at(-1).method,'POST'));check(()=>assert.equal(JSON.stringify(createPlaces.calls.at(-1).body),JSON.stringify({display_name:'合成统一取件站',aliases:[manualNameA,manualNameB]})));
  check(()=>assert.equal(createPlaces.nodes.get('modal').open,false));check(()=>assert.equal(JSON.stringify(manualPlaces),placesBefore));check(()=>assert.equal(createPlaces.calls.some(call=>/accounts|sync|browser|qr|sms/.test(call.url)),false));
  const savedGroup={id:manualGroupId,display_name:'合成统一取件站',aliases:[manualNameA,manualNameB]},savedData={groups:[savedGroup],places:manualPlaces.map((place,index)=>({...place,group_id:index<2?manualGroupId:''}))};
  const editingPlaces=makeContext([]);let rejectPlaceSave=false;
  editingPlaces.setHandler(async(url,body,method)=>{if(method==='PATCH'&&rejectPlaceSave)throw Object.assign(new Error('合成冲突，原设置保留。'),{status:409});return url==='/api/place-aliases'?savedData:url==='/api/settings'?{access_mode:'trusted_lan'}:{};});
  await editingPlaces.UI.managePickupPlaces('',manualGroupId);
  check(()=>assert.equal(editingPlaces.nodes.get('place-alias-choice-1').checked,true));check(()=>assert.equal(editingPlaces.nodes.get('place-display-name').value,'合成统一取件站'));
  editingPlaces.nodes.get('place-display-name').value='合成新显示名';rejectPlaceSave=true;await editingPlaces.nodes.get('place-alias-form').onsubmit({preventDefault(){}});
  check(()=>assert.equal(editingPlaces.calls.at(-1).method,'PATCH'));check(()=>assert.equal(editingPlaces.calls.at(-1).url,'/api/place-aliases/'+manualGroupId));check(()=>assert.equal(editingPlaces.nodes.get('modal').open,true));check(()=>assert.equal(editingPlaces.nodes.get('place-display-name').value,'合成新显示名'));check(()=>assert.match(editingPlaces.nodes.get('place-alias-error').textContent,/合成冲突/));
  const callsBeforeLocal=editingPlaces.calls.length;editingPlaces.nodes.get('place-alias-choice-0').checked=false;editingPlaces.nodes.get('place-alias-choice-1').checked=false;await editingPlaces.nodes.get('place-alias-form').onsubmit({preventDefault(){}});check(()=>assert.equal(editingPlaces.calls.length,callsBeforeLocal));
  await editingPlaces.nodes.get('place-alias-undo-0').onclick();check(()=>assert.equal(editingPlaces.calls.at(-1).method,'DELETE'));check(()=>assert.equal(editingPlaces.calls.at(-1).body,undefined));check(()=>assert.equal(editingPlaces.nodes.get('modal').open,false));
  const readOnlyPlaces=makeContext([]);readOnlyPlaces.setHandler(async url=>url==='/api/place-aliases'?savedData:{access_mode:'session'});await readOnlyPlaces.UI.managePickupPlaces('',manualGroupId);
  check(()=>assert.equal(readOnlyPlaces.nodes.get('place-display-name').readOnly,true));check(()=>assert.equal(readOnlyPlaces.nodes.get('place-alias-save').disabled,true));check(()=>assert.equal(readOnlyPlaces.nodes.get('place-alias-undo-0').disabled,true));check(()=>assert.equal(readOnlyPlaces.nodes.get('place-alias-choice-0').disabled,true));check(()=>assert.match(readOnlyPlaces.context.modalHtml,/修改请连接家中 Wi-Fi/));check(()=>assert.equal(readOnlyPlaces.nodes.get('place-choice-count').textContent,'已选 2 个原名'));
  await readOnlyPlaces.nodes.get('place-alias-form').onsubmit({preventDefault(){}});await readOnlyPlaces.nodes.get('place-alias-undo-0').onclick();check(()=>assert.equal(readOnlyPlaces.calls.length,2));
  const assignedPlaces=makeContext([]),otherGroup={id:'b'.repeat(32),display_name:'合成另一地点组',aliases:[manualNameC]};assignedPlaces.setHandler(async url=>url==='/api/place-aliases'?{groups:[savedGroup,otherGroup],places:[...savedData.places.slice(0,2),{...manualPlaces[2],group_id:otherGroup.id}]}:{access_mode:'trusted_lan'});await assignedPlaces.UI.managePickupPlaces('',manualGroupId);check(()=>assert.equal(assignedPlaces.nodes.get('place-alias-choice-2').disabled,true));assignedPlaces.context.closeModal();
  const latePlaces=makeContext([]);let resolvePlaces;latePlaces.setHandler(url=>url==='/api/place-aliases'?new Promise(resolve=>{resolvePlaces=resolve;}):Promise.resolve({access_mode:'trusted_lan'}));const delayedPlaces=latePlaces.UI.managePickupPlaces();await new Promise(resolve=>setImmediate(resolve));latePlaces.context.closeModal();resolvePlaces(savedData);await delayedPlaces;check(()=>assert.equal(latePlaces.nodes.get('modal').open,false));check(()=>assert.equal(latePlaces.nodes.has('place-alias-form'),false));check(()=>assert.equal(latePlaces.calls[0].signal.aborted,true));
  const escapedPlaces=makeContext([]),unsafePlace='<img src=x onerror=SYNTHETIC()>站';escapedPlaces.setHandler(async url=>url==='/api/place-aliases'?{groups:[],places:[{name:unsafePlace,current_count:0,total_count:0,group_id:'',providers:[]}]}:{access_mode:'trusted_lan'});await escapedPlaces.UI.managePickupPlaces();check(()=>assert.match(escapedPlaces.context.modalHtml,/&lt;img src=x onerror=SYNTHETIC\(\)&gt;站/));check(()=>assert.doesNotMatch(escapedPlaces.context.modalHtml,/<img src=x/));escapedPlaces.context.closeModal();
  const placeSettings=makeContext([]);placeSettings.UI.settings({access_mode:'trusted_lan'});placeSettings.UI.settings({access_mode:'session'});check(()=>assert.equal((placeSettings.nodes.get('settings-view').innerHTML.match(/class="settings-card place-settings-card"/g)||[]).length,1));check(()=>assert.match(placeSettings.nodes.get('settings-view').innerHTML,/data-action="manage-pickup-places"/));
  const manualProjected={...aliasRecord,location:manualNameA,location_display:'合成统一取件站',location_aliases:[manualNameA,manualNameB],location_original_names:[manualNameA,manualNameC],location_merge_reason:'manual',location_manual_group_id:manualGroupId,location_alias_sources:[{name:manualNameB,kind:'manual'}]};
  check(()=>assert.equal(L.mappedLocation(manualProjected,manualNameB),'合成统一取件站'));check(()=>assert.equal(L.mappedLocation(manualProjected,manualNameC),manualNameC));check(()=>assert.equal(L.originalLocations(manualProjected).includes(manualNameC),true));
  const manualEvidence=makeContext([]);manualEvidence.context.state.parcels=[manualProjected];manualEvidence.UI.detail(manualProjected.id,undefined,{autoTrace:false});check(()=>assert.match(manualEvidence.context.modalHtml,/原始地点与手工归一/));check(()=>assert.match(manualEvidence.context.modalHtml,/本包裹平台原名/));check(()=>assert.match(manualEvidence.context.modalHtml,/手工归一名称/));check(()=>assert.match(manualEvidence.context.modalHtml,/查看或撤销地点归一/));manualEvidence.context.closeModal();
  check(()=>assert.equal(L.shortQueryTime('',Date.now()),'暂无'));check(()=>assert.equal(L.shortQueryTime('not-a-time',Date.now()),'时间未明'));
  check(()=>assert.doesNotMatch(L.shortQueryTime('2026-10-23T10:01:00','2026-10-23T12:00:00'),/10\/23/));
  // NAS-shared family sorting: all phones, optimistic revisions, no platform calls.
  const orderPhones=[{id:'order-a',owner:'合成甲',phone:'19900000001',connections:[{account_id:'synthetic-fc',provider:'fengchao',status:'ready',has_credentials:true}]},{id:'order-b',owner:'合成乙',phone:'19900000002',connections:[]},{id:'order-c',owner:'合成丙',phone:'19900000003',connections:[]}];
  const orderMetadata=(mode='manual',revision=7)=>({mode,revision,manual_ids:orderPhones.map(phone=>phone.id)});
  const orderReply=(mode='manual',revision=7,rows=orderPhones)=>({ok:true,phone_sorting:orderMetadata(mode,revision),phones:rows.map(({connections,...phone})=>({...phone}))});
  const orderIds=view=>Array.from(view.nodes.get('phone-order-list').innerHTML.matchAll(/data-phone-order-id="([^"]+)"/g),match=>match[1]);
  const startOrderView=()=>{const view=makeContext(orderPhones);view.context.state.phone_sorting=orderMetadata();view.setHandler(async()=>orderReply());return view;};
  const unavailableSort=makeContext(orderPhones);unavailableSort.UI.renderPhones();check(()=>assert.equal(unavailableSort.nodes.get('family-sort').disabled,true));check(()=>assert.equal(unavailableSort.nodes.get('family-order-edit').disabled,true));
  const emptySort=makeContext([]);emptySort.context.state.phone_sorting=orderMetadata();emptySort.UI.renderPhones();check(()=>assert.equal(emptySort.nodes.get('family-order-edit').disabled,true));
  const automaticOrder=startOrderView();automaticOrder.nodes.get('family-search').value='合成乙';automaticOrder.context.scrollY=720;automaticOrder.setHandler(async(url,body)=>orderReply(body.mode,8,[orderPhones[2],orderPhones[1],orderPhones[0]]));
  automaticOrder.UI.renderPhones();check(()=>assert.equal(automaticOrder.nodes.get('family-sort').value,'manual'));await automaticOrder.UI.setPhoneSort('name_asc');
  check(()=>assert.equal(JSON.stringify(automaticOrder.calls[0].body),JSON.stringify({mode:'name_asc',revision:7})));check(()=>assert.equal(automaticOrder.calls[0].method,'PUT'));check(()=>assert.equal(automaticOrder.calls[0].url,'/api/phones/order'));
  check(()=>assert.deepEqual(Array.from(automaticOrder.context.state.phones,phone=>phone.id),['order-c','order-b','order-a']));check(()=>assert.equal(automaticOrder.context.state.phones[2].connections[0].account_id,'synthetic-fc'));
  check(()=>assert.equal(automaticOrder.nodes.get('family-search').value,'合成乙'));check(()=>assert.equal(automaticOrder.nodes.get('family-visible-count').textContent,'显示 1 / 3 个号码'));check(()=>assert.equal(automaticOrder.context.scrollY,720));check(()=>assert.equal(automaticOrder.storageWrites.length,0));
  await automaticOrder.UI.setPhoneSort('manual');check(()=>assert.equal(Object.hasOwn(automaticOrder.calls.at(-1).body,'phone_ids'),false));check(()=>assert.equal(automaticOrder.calls.at(-1).body.mode,'manual'));
  const cancelOrder=startOrderView();cancelOrder.nodes.get('family-search').value='合成乙';cancelOrder.context.scrollY=300;await cancelOrder.UI.managePhoneOrder();
  check(()=>assert.deepEqual(orderIds(cancelOrder),['order-a','order-b','order-c']));check(()=>assert.match(cancelOrder.context.modalHtml,/全部 3 位家人/));check(()=>assert.equal(cancelOrder.calls.length,1));check(()=>assert.equal(cancelOrder.calls[0].method,'GET'));
  cancelOrder.nodes.get('phone-order-top-2').onclick();check(()=>assert.deepEqual(orderIds(cancelOrder),['order-c','order-a','order-b']));check(()=>assert.equal(cancelOrder.nodes.get('phone-order-grip-0').focused,true));cancelOrder.nodes.get('phone-order-cancel').onclick();
  check(()=>assert.equal(cancelOrder.nodes.get('modal').open,false));check(()=>assert.equal(cancelOrder.calls.length,1));check(()=>assert.deepEqual(Array.from(cancelOrder.context.state.phones,phone=>phone.id),['order-a','order-b','order-c']));check(()=>assert.equal(cancelOrder.nodes.get('family-search').value,'合成乙'));check(()=>assert.equal(cancelOrder.context.scrollY,300));
  const saveOrder=startOrderView();saveOrder.setHandler(async(url,body,method)=>method==='PUT'?orderReply('manual',8,body.phone_ids.map(id=>orderPhones.find(phone=>phone.id===id))):orderReply());await saveOrder.UI.managePhoneOrder();
  saveOrder.nodes.get('phone-order-down-0').onclick();saveOrder.nodes.get('phone-order-up-2').onclick();check(()=>assert.deepEqual(orderIds(saveOrder),['order-b','order-c','order-a']));await saveOrder.nodes.get('phone-order-save').onclick();
  check(()=>assert.equal(JSON.stringify(saveOrder.calls.at(-1).body),JSON.stringify({mode:'manual',revision:7,phone_ids:['order-b','order-c','order-a']})));check(()=>assert.equal(saveOrder.calls.at(-1).method,'PUT'));check(()=>assert.equal(saveOrder.nodes.get('modal').open,false));check(()=>assert.deepEqual(Array.from(saveOrder.context.state.phones,phone=>phone.id),['order-b','order-c','order-a']));
  const conflictOrder=startOrderView();let orderConflict=true;
  conflictOrder.setHandler(async(url,body,method)=>{if(method==='PUT'&&orderConflict)throw Object.assign(new Error('SYNTHETIC_CONFLICT'),{status:409});return orderReply('manual',orderConflict?7:9);});
  await conflictOrder.UI.managePhoneOrder();conflictOrder.nodes.get('phone-order-top-2').onclick();const conflictDraft=orderIds(conflictOrder);await conflictOrder.nodes.get('phone-order-save').onclick();
  check(()=>assert.deepEqual(orderIds(conflictOrder),conflictDraft));check(()=>assert.equal(conflictOrder.nodes.get('phone-order-save').disabled,true));check(()=>assert.match(conflictOrder.nodes.get('phone-order-error').textContent,/草稿未覆盖最新设置/));check(()=>assert.equal(conflictOrder.nodes.get('phone-order-reload').classList.contains('hidden'),false));
  const conflictCalls=conflictOrder.calls.length;await conflictOrder.nodes.get('phone-order-save').onclick();check(()=>assert.equal(conflictOrder.calls.length,conflictCalls));orderConflict=false;await conflictOrder.nodes.get('phone-order-reload').onclick();check(()=>assert.deepEqual(orderIds(conflictOrder),['order-a','order-b','order-c']));check(()=>assert.equal(conflictOrder.context.state.phone_sorting.revision,9));check(()=>assert.equal(conflictOrder.calls.at(-1).method,'GET'));conflictOrder.context.closeModal();
  const touchOrder=startOrderView();await touchOrder.UI.managePhoneOrder();const touchHost=touchOrder.nodes.get('phone-order-list');touchHost.contains=()=>true;touchOrder.context.document.elementFromPoint=()=>({closest:()=>({dataset:{phoneOrderId:'order-c'}})});
  const touchGrip=touchOrder.nodes.get('phone-order-grip-0');touchGrip.onpointerdown({pointerType:'touch',pointerId:7,isPrimary:true,preventDefault(){}});touchGrip.onpointermove({pointerId:7,clientX:60,clientY:190});touchGrip.onpointerup({pointerId:7,clientX:60,clientY:190});
  check(()=>assert.deepEqual(orderIds(touchOrder),['order-b','order-c','order-a']));check(()=>assert.equal(touchOrder.calls.length,1));check(()=>assert.equal(touchOrder.nodes.get('phone-order-grip-2').focused,true));
  const cancelledGrip=touchOrder.nodes.get('phone-order-grip-0');cancelledGrip.onpointerdown({pointerType:'touch',pointerId:8,preventDefault(){}});cancelledGrip.onpointercancel();cancelledGrip.onpointerup({pointerId:8,clientX:60,clientY:190});check(()=>assert.deepEqual(orderIds(touchOrder),['order-b','order-c','order-a']));
  let draggedId='';const transfer={setData(type,value){assert.equal(type,'text/plain');draggedId=value;}};const nativeGrip=touchOrder.nodes.get('phone-order-grip-2');nativeGrip.ondragstart({dataTransfer:transfer});nativeGrip.onpointercancel();touchOrder.context.document.elementFromPoint=()=>({closest:()=>({dataset:{phoneOrderId:'order-b'}})});touchHost.ondrop({clientX:60,clientY:50,preventDefault(){}});
  check(()=>assert.equal(draggedId,'order-a'));check(()=>assert.deepEqual(orderIds(touchOrder),['order-a','order-b','order-c']));check(()=>assert.equal(touchOrder.calls.length,1));touchOrder.context.closeModal();
  const lateOrder=startOrderView();let resolveOrder;lateOrder.setHandler(()=>new Promise(resolve=>{resolveOrder=resolve;}));const openingOrder=lateOrder.UI.managePhoneOrder();lateOrder.context.closeModal();resolveOrder(orderReply());await openingOrder;
  check(()=>assert.equal(lateOrder.nodes.get('modal').open,false));check(()=>assert.equal(lateOrder.nodes.has('phone-order-list'),false));check(()=>assert.equal(lateOrder.calls[0].signal.aborted,true));
  const lateSaveOrder=startOrderView();lateSaveOrder.setHandler(async(url,body,method)=>method==='PUT'?new Promise(resolve=>{resolveOrder=resolve;}):orderReply());await lateSaveOrder.UI.managePhoneOrder();lateSaveOrder.nodes.get('phone-order-top-2').onclick();const pendingOrderSave=lateSaveOrder.nodes.get('phone-order-save').onclick();lateSaveOrder.context.closeModal();resolveOrder(orderReply('manual',8,[orderPhones[2],orderPhones[0],orderPhones[1]]));await pendingOrderSave;
  check(()=>assert.equal(lateSaveOrder.nodes.get('modal').open,false));check(()=>assert.deepEqual(Array.from(lateSaveOrder.context.state.phones,phone=>phone.id),['order-a','order-b','order-c']));check(()=>assert.equal(lateSaveOrder.calls.at(-1).signal.aborted,true));
  const malformedOrder=startOrderView();malformedOrder.setHandler(async()=>orderReply('manual',7,[orderPhones[0],orderPhones[0]]));await malformedOrder.UI.managePhoneOrder();check(()=>assert.match(malformedOrder.context.modalHtml,/排序结果暂时无法核对/));check(()=>assert.equal(malformedOrder.calls.length,1));malformedOrder.context.closeModal();
  const escapedOrder=startOrderView();escapedOrder.setHandler(async()=>orderReply('manual',7,[{...orderPhones[0],owner:'<img src=x onerror=SYNTHETIC()>合成甲'},...orderPhones.slice(1)]));await escapedOrder.UI.managePhoneOrder();check(()=>assert.match(escapedOrder.nodes.get('phone-order-list').innerHTML,/&lt;img src=x onerror=SYNTHETIC\(\)&gt;/));check(()=>assert.doesNotMatch(escapedOrder.nodes.get('phone-order-list').innerHTML,/<img src=x/));escapedOrder.context.closeModal();
  const newerOrder=startOrderView();newerOrder.setHandler(()=>new Promise(resolve=>{resolveOrder=resolve;}));const automaticPending=newerOrder.UI.setPhoneSort('phone_asc');newerOrder.context.state.phone_sorting=orderMetadata('pending_desc',9);newerOrder.context.state.phones=[orderPhones[1],orderPhones[0],orderPhones[2]];resolveOrder(orderReply('phone_asc',8));await automaticPending;
  check(()=>assert.equal(newerOrder.context.state.phone_sorting.revision,9));check(()=>assert.equal(newerOrder.nodes.get('family-sort').value,'pending_desc'));check(()=>assert.deepEqual(Array.from(newerOrder.context.state.phones,phone=>phone.id),['order-b','order-a','order-c']));
  for(const manualIds of [undefined,[],['order-a','order-a','order-c'],['order-a','order-b','UNKNOWN'],['order-a','order-b',{}]]){
    const invalidOrder=startOrderView();invalidOrder.setHandler(async()=>({...orderReply(),phone_sorting:{...orderMetadata(),manual_ids:manualIds}}));await invalidOrder.UI.managePhoneOrder();
    check(()=>assert.match(invalidOrder.context.modalHtml,/排序结果暂时无法核对/));check(()=>assert.equal(invalidOrder.calls.length,1));invalidOrder.context.closeModal();
  }
  const autoConflict=startOrderView();autoConflict.nodes.get('family-search').value='合成乙';autoConflict.context.modal('合成正在登录','<input id="synthetic-keep-input" value="SYNTHETIC_UNSENT_TEXT">');let autoRejected=true;
  autoConflict.setHandler(async(url,body,method)=>{if(method==='PUT'&&autoRejected)throw Object.assign(new Error('SYNTHETIC_CONFLICT'),{status:409});return orderReply(method==='GET'?'phone_asc':body.mode,method==='GET'?9:10,[orderPhones[1],orderPhones[0],orderPhones[2]]);});
  await autoConflict.UI.setPhoneSort('name_asc');check(()=>assert.deepEqual(autoConflict.calls.map(call=>call.method),['PUT','GET']));check(()=>assert.equal(autoConflict.context.state.phone_sorting.revision,9));check(()=>assert.equal(autoConflict.nodes.get('family-sort').value,'phone_asc'));check(()=>assert.equal(autoConflict.nodes.get('synthetic-keep-input').value,'SYNTHETIC_UNSENT_TEXT'));check(()=>assert.equal(autoConflict.nodes.get('modal').open,true));check(()=>assert.equal(autoConflict.nodes.get('family-search').value,'合成乙'));check(()=>assert.match(autoConflict.toasts.at(-1),/未覆盖.*重新选择/));
  autoRejected=false;await autoConflict.UI.setPhoneSort('name_asc');check(()=>assert.equal(autoConflict.calls.at(-1).body.revision,9));check(()=>assert.equal(autoConflict.context.state.phone_sorting.revision,10));autoConflict.context.closeModal();
  const newerPreflight=startOrderView();newerPreflight.setHandler(()=>new Promise(resolve=>{resolveOrder=resolve;}));const preflightPending=newerPreflight.UI.managePhoneOrder();newerPreflight.context.state.phone_sorting=orderMetadata('phone_asc',9);newerPreflight.context.state.phones=[orderPhones[2],orderPhones[0],orderPhones[1]];resolveOrder(orderReply('phone_asc',8));await preflightPending;
  check(()=>assert.deepEqual(orderIds(newerPreflight),['order-c','order-a','order-b']));newerPreflight.setHandler(async()=>orderReply('manual',10));await newerPreflight.nodes.get('phone-order-save').onclick();check(()=>assert.equal(newerPreflight.calls.at(-1).body.revision,9));
  check(()=>assert.ok([automaticOrder,cancelOrder,saveOrder,conflictOrder,touchOrder,lateOrder,lateSaveOrder,malformedOrder,escapedOrder,newerOrder].every(view=>view.calls.every(call=>call.url==='/api/phones/order'))));
  // Local pickup presentation: recipient-only grouping and natural numeric codes.
  check(()=>assert.equal(JSON.stringify(L.readPickupPresentation({getItem:()=>null})),JSON.stringify({mode:'cards',sort:'platform'})));
  check(()=>assert.equal(JSON.stringify(L.readPickupPresentation({getItem:key=>key.endsWith('-view')?'compact':'phone'})),JSON.stringify({mode:'compact',sort:'phone'})));
  check(()=>assert.equal(JSON.stringify(L.readPickupPresentation({getItem:()=> 'invalid'})),JSON.stringify({mode:'cards',sort:'platform'})));
  check(()=>assert.equal(JSON.stringify(L.readPickupPresentation({getItem(){throw Error('SYNTHETIC_STORAGE_UNAVAILABLE');}})),JSON.stringify({mode:'cards',sort:'platform'})));
  const takePhones=[{id:'take-b',owner:'合成乙',phone:'19900000002'},{id:'take-a',owner:'合成甲',phone:'19900000001'}];
  const takeRecord=(id,code,ids=[],extra={})=>sampleParcel({id,status:'pending',title:'合成完整商品标题，不在商品模式裁切',owner:'合成收件人',phone:'199****0001',phone_full:'19900000001',phone_display_kind:'recipient',pickup_code:code,location:'合成同一门店',recipient_phone_ids:ids,...extra});
  const takeRecords=[takeRecord('take-5-2-3','5-2-3',['take-a']),takeRecord('take-5-1-4','5-1-4',['take-a']),takeRecord('take-b2','9-3-4',['take-b']),takeRecord('take-unknown','1-1-1',[],{phone_display_kind:'account'}),takeRecord('take-many','2-2-2',['take-a','take-b'])];
  const originalTake=JSON.stringify(takeRecords);
  check(()=>assert.deepEqual(Array.from(L.pickupDisplayOrder(takeRecords,'code',takePhones),record=>record.id),['take-unknown','take-many','take-5-1-4','take-5-2-3','take-b2']));
  check(()=>assert.deepEqual(Array.from(L.pickupDisplayOrder(takeRecords,'phone',takePhones),record=>record.id),['take-b2','take-5-1-4','take-5-2-3','take-many','take-unknown']));
  check(()=>assert.deepEqual(Array.from(L.pickupDisplayOrder(takeRecords,'platform',takePhones),record=>record.id),takeRecords.map(record=>record.id)));
  check(()=>assert.equal(JSON.stringify(takeRecords),originalTake));
  const tieRecords=[takeRecord('z-first','5-01-4',['take-a']),takeRecord('a-second','5-1-4',['take-a']),takeRecord('missing','',['take-a'])];
  check(()=>assert.deepEqual(Array.from(L.pickupDisplayOrder(tieRecords,'code',takePhones),record=>record.id),['z-first','a-second','missing']));
  check(()=>assert.equal(L.pickupRecipientGroup(takeRecords[3],takePhones).kind,'unknown'));
  check(()=>assert.equal(L.pickupRecipientGroup(takeRecord('fake-id','1',['not-a-phonebook-id']),takePhones).kind,'unknown'));
  check(()=>assert.equal(L.pickupRecipientGroup({...takeRecords[0],owner_conflict:true},takePhones).kind,'ambiguous'));
  check(()=>assert.equal(L.pickupRecipientGroup(takeRecords[4],takePhones).kind,'ambiguous'));
  check(()=>assert.equal(L.pickupRecipientGroup(takeRecords[0],takePhones).phone.id,'take-a'));
  const takeView=makeContext(takePhones);takeView.context.state.parcels=takeRecords;takeView.UI.showPickupPresentation();takeView.nodes.get('pickup-view-mode').value='compact';takeView.nodes.get('pickup-view-sort').value='phone';takeView.nodes.get('pickup-view-layout').value='double';takeView.nodes.get('pickup-presentation-form').onsubmit({preventDefault(){}});
  const takeMarkup=takeView.nodes.get('pickup-list').innerHTML;
  check(()=>assert.equal(takeView.nodes.get('modal').open,false));check(()=>assert.equal(takeView.nodes.get('pickup-list').dataset.presentation,'compact'));
  check(()=>assert.equal((takeMarkup.match(/class="pickup-home-card pickup-only-card"/g)||[]).length,5));
  check(()=>assert.doesNotMatch(takeMarkup,/pickup-item-title|合成完整商品标题|pickup-home-footer|pickup-source-button/));
  check(()=>assert.match(takeMarkup,/19900000002/));check(()=>assert.match(takeMarkup,/多号码 · 归属待核对/));check(()=>assert.match(takeMarkup,/收件号码未确认/));
  check(()=>assert.ok(takeMarkup.indexOf('19900000002')<takeMarkup.indexOf('19900000001')));
  check(()=>assert.ok(takeMarkup.indexOf('>5-1-4</')<takeMarkup.indexOf('>5-2-3</')));
  check(()=>assert.match(takeMarkup,/data-action="detail"[^>]*aria-label="查看包裹详情"/));
  check(()=>assert.equal(takeView.stored.get('family-parcel-pickup-view'),'compact'));check(()=>assert.equal(takeView.stored.get('family-parcel-pickup-order'),'phone'));check(()=>assert.equal(takeView.stored.get('family-parcel-pickup-layout'),'double'));check(()=>assert.equal(takeView.calls.length,0));
  takeView.context.state.phones=[...takePhones].reverse();takeView.UI.renderPickupHome();check(()=>assert.ok(takeView.nodes.get('pickup-list').innerHTML.indexOf('19900000001')<takeView.nodes.get('pickup-list').innerHTML.indexOf('19900000002')));
  const retentionTake={...takeRecords[0],pickup_attention:{kind:'retained'},pickup_attention_sources:[{provider:'fengchao',status_text:'滞留中'}],pickup_code_conflict:true,pickup_verification:{kind:'receipt_uncertain',label:'取走待核实',message:'合成平台投递证据'}};
  const retainedTakeCard=takeView.UI.pickupHomeCard(retentionTake);check(()=>assert.doesNotMatch(retainedTakeCard,/pickup-retained/));check(()=>assert.doesNotMatch(retainedTakeCard,/丰巢滞留中/));check(()=>assert.equal(L.pickupHomeModel([retentionTake]).totalConfirmed,0));check(()=>assert.match(takeView.UI.pickupHomeCard({...retentionTake,pickup_code_conflict:false}),/pickup-retained/));check(()=>assert.match(retainedTakeCard,/多个来源取件码不一致/));check(()=>assert.match(retainedTakeCard,/取走待核实/));
  const unknownCompact=takeView.UI.pickupHomeCard(takeRecord('no-phone','3',[],{phone:'',phone_full:''}));check(()=>assert.match(unknownCompact,/收件号码未确认/));check(()=>assert.doesNotMatch(unknownCompact,/合成收件人|合成完整商品/));
  const accountCompact=takeView.UI.pickupHomeCard(takeRecords[3]);check(()=>assert.match(accountCompact,/>账号 19900000001</));
  const escapedCompact=takeView.UI.pickupHomeCard(takeRecord('unsafe-code','<img src=x onerror="SYNTHETIC()">',['take-a']));check(()=>assert.doesNotMatch(escapedCompact,/<img src=x/));check(()=>assert.match(escapedCompact,/&lt;img src=x/));
  check(()=>assert.match(takeView.UI.pickupHomeCard(takeRecord('long-code','123456789012',['take-a'])),/pickup-only-long/));check(()=>assert.match(takeView.UI.pickupHomeCard(takeRecord('long-segments','12-3456-789012',['take-b'])),/pickup-only-long/));check(()=>assert.doesNotMatch(takeView.UI.pickupHomeCard(takeRecord('normal-code','5-1-4',['take-a'])),/pickup-only-long/));
  const savedTakeWrites=takeView.storageWrites.length;takeView.UI.showPickupPresentation();takeView.nodes.get('pickup-view-mode').value='cards';takeView.nodes.get('pickup-presentation-cancel').onclick();check(()=>assert.equal(takeView.storageWrites.length,savedTakeWrites));takeView.UI.renderPickupHome();check(()=>assert.equal(takeView.nodes.get('pickup-list').dataset.presentation,'compact'));
  takeView.UI.showPickupPresentation();takeView.nodes.get('pickup-view-mode').value='cards';takeView.nodes.get('pickup-view-sort').value='code';takeView.nodes.get('pickup-presentation-form').onsubmit({preventDefault(){}});check(()=>assert.match(takeView.nodes.get('pickup-list').innerHTML,/合成完整商品标题，不在商品模式裁切/));check(()=>assert.match(takeView.nodes.get('pickup-list').innerHTML,/pickup-home-footer/));
  takeView.UI.showPickupPresentation();check(()=>assert.equal(takeView.nodes.get('pickup-view-sort').value,'code'));check(()=>assert.equal(takeView.nodes.get('pickup-view-mode').value,'cards'));takeView.context.closeModal();
  const blockedTake=makeContext(takePhones,{storage:{getItem(){throw Error('SYNTHETIC_STORAGE_UNAVAILABLE');},setItem(){throw Error('SYNTHETIC_STORAGE_UNAVAILABLE');}}});blockedTake.context.state.parcels=[takeRecords[0]];blockedTake.UI.showPickupPresentation();blockedTake.nodes.get('pickup-view-mode').value='compact';blockedTake.nodes.get('pickup-presentation-form').onsubmit({preventDefault(){}});check(()=>assert.equal(blockedTake.nodes.get('pickup-list').dataset.presentation,'compact'));check(()=>assert.equal(blockedTake.calls.length,0));
  const separatePlaces=makeContext(takePhones);separatePlaces.context.state.parcels=[takeRecord('place-a-big','5-2-3',['take-a']),takeRecord('place-b-small','1-1-1',['take-b'],{location:'合成另一门店'}),takeRecord('place-a-small','5-1-4',['take-a'])];separatePlaces.UI.showPickupPresentation();separatePlaces.nodes.get('pickup-view-sort').value='code';separatePlaces.nodes.get('pickup-presentation-form').onsubmit({preventDefault(){}});const separateMarkup=separatePlaces.nodes.get('pickup-list').innerHTML;check(()=>assert.ok(separateMarkup.indexOf('>5-1-4</')<separateMarkup.indexOf('>5-2-3</')));check(()=>assert.equal((separateMarkup.match(/class="pickup-location-group"/g)||[]).length,2));
  check(()=>assert.match(indexSource,/id="pickup-presentation-button"[^>]*data-action="pickup-presentation"/));
  // Attention v1: current pickup risk is separate from historical completeness.
  const alertAccounts=[{id:'alert-login',provider:'jd',label:'合成京东甲',owner:'合成甲',phone_id:'alert-phone',phone:'19900000001',enabled:true,has_credentials:true,status:'auth_expired',login_state:{kind:'expired',label:'登录失效',tone:'danger'}},{id:'alert-query',provider:'pdd',label:'合成拼多多乙',owner:'合成乙',enabled:true,has_credentials:true,status:'network_error',login_state:{kind:'authenticated',label:'已登录',tone:'success'}},{id:'alert-history',provider:'jd',label:'合成历史说明',enabled:true,has_credentials:true,status:'partial',login_state:{kind:'authenticated',label:'已登录',tone:'success'}},{id:'alert-new',provider:'fengchao',enabled:true,has_credentials:false,status:'not_connected'}];
  const alertItem=(account_id,extra={})=>({account_id,kind:'query',tone:'warning',title:'合成查询失败',reason:'合成平台本轮未返回结果，尚无登录失效证据。',impact:'coverage',action:'retry',pending_count:0,in_transit_count:1,covered_count:0,last_attempt:'2026-10-24T10:00:00+08:00',last_success:'2026-10-24T09:00:00+08:00',...extra});
  const alertItems=[alertItem('alert-login',{kind:'login',tone:'danger',title:'登录已失效',reason:'合成账号需要重新登录；关联待取不代表取件码已经失效。',impact:'pickup',action:'login',pending_count:3,covered_count:1}),alertItem('alert-query'),alertItem('alert-history',{kind:'partial',tone:'info',title:'独立业务物流未返回',reason:'合成历史详情尚不支持，当前未标为取件影响。',impact:'none',action:'inspect'})];
  const alertSnapshot={accounts:alertAccounts,attention:{schema_version:1,action_count:999,pickup_count:999,coverage_count:999,items:alertItems}};
  const alertModel=L.accountAttention(alertSnapshot);check(()=>assert.equal(alertModel.action_count,2));check(()=>assert.equal(alertModel.pickup_count,1));check(()=>assert.equal(alertModel.coverage_count,1));check(()=>assert.equal(alertModel.items.length,3));
  check(()=>assert.equal(alertModel.items[0].pending_count,3));check(()=>assert.equal(alertModel.items[0].covered_count,1));
  const dangerousAttention=L.accountAttention({accounts:alertAccounts,attention:{schema_version:1,items:[{...alertItems[0],credentials:{cookie:'SYNTHETIC_SECRET'},raw_payload:'SYNTHETIC_SECRET'},alertItems[0],alertItem('missing-account'),alertItem('alert-new',{action:'unknown'})]}});
  check(()=>assert.equal(dangerousAttention.items.length,1));check(()=>assert.doesNotMatch(JSON.stringify(dangerousAttention),/SYNTHETIC_SECRET|credentials|raw_payload/));
  for(const bad of [{kind:'unknown'},{tone:'success'},{impact:'everything'},{action:'send_sms'},{title:''},{reason:null}])check(()=>assert.equal(L.accountAttention({accounts:alertAccounts,attention:{schema_version:1,items:[alertItem('alert-query',bad)]}}).items.length,0));
  check(()=>assert.equal(L.accountAttention({accounts:alertAccounts,attention:{schema_version:1,items:[alertItem('alert-query',{pending_count:true,covered_count:500,in_transit_count:-1})]}}).items[0].covered_count,0));
  const fallbackAlerts=L.accountAttention({accounts:[...alertAccounts,{id:'alert-verification',provider:'cainiao',enabled:true,has_credentials:true,status:'verification_required'},{id:'alert-paused',provider:'fengchao',enabled:false,has_credentials:true,status:'auth_expired'}]});
  check(()=>assert.deepEqual(Array.from(fallbackAlerts.items,item=>item.account_id),['alert-login','alert-verification']));check(()=>assert.equal(fallbackAlerts.pickup_count,0));check(()=>assert.equal(fallbackAlerts.items.some(item=>item.account_id==='alert-new'||item.account_id==='alert-history'||item.account_id==='alert-query'),false));
  const alertView=makeContext([{id:'alert-phone',owner:'合成甲',phone:'19900000001'}]);alertView.context.state.accounts=alertAccounts;alertView.context.state.attention=alertSnapshot.attention;alertView.UI.renderRefreshStatus();
  check(()=>assert.equal(alertView.nodes.get('pickup-account-issue').textContent,'取件提醒 · 1'));check(()=>assert.equal(alertView.nodes.get('pickup-account-issue').classList.contains('hidden'),false));check(()=>assert.match(alertView.nodes.get('pickup-account-issue').attributes['aria-label'],/1 个账号/));
  check(()=>assert.equal(alertView.nodes.get('attention-count').textContent,'2 个账号需处理'));check(()=>assert.match(alertView.nodes.get('attention-items').innerHTML,/合成平台本轮未返回结果/));check(()=>assert.match(alertView.nodes.get('attention-items').innerHTML,/尝试.*成功/));check(()=>assert.match(alertView.nodes.get('attention-items').innerHTML,/data-id="alert-login" data-attention-action="login"/));
  alertView.UI.showAccountAttention(true);check(()=>assert.match(alertView.context.modalHtml,/data-id="alert-login"/));check(()=>assert.doesNotMatch(alertView.context.modalHtml,/data-id="alert-query"|data-id="alert-history"/));check(()=>assert.equal(alertView.calls.length,0));
  await alertView.click({action:'attention-action',id:'alert-login',attentionAction:'login'});check(()=>assert.deepEqual(alertView.connectedIds,['alert-login']));check(()=>assert.equal(alertView.calls.length,0));
  await alertView.click({action:'attention-reason',id:'alert-query'});check(()=>assert.match(alertView.context.modalTitle,/拼多多/));check(()=>assert.match(alertView.context.modalHtml,/data-id="alert-query"/));check(()=>assert.equal(alertView.calls.length,0));
  let resolveAlertRetry;alertView.setHandler(()=>new Promise(resolve=>{resolveAlertRetry=resolve;}));alertView.nodes.get('attention-details').open=true;
  const retryAlert=alertView.UI.handleAttentionAction('alert-query','retry');await alertView.UI.handleAttentionAction('alert-query','retry');check(()=>assert.equal(alertView.calls.length,1));check(()=>assert.equal(alertView.calls[0].url,'/api/accounts/alert-query/sync'));check(()=>assert.equal(JSON.stringify(alertView.calls[0].body),'{}'));
  check(()=>assert.match(alertView.nodes.get('attention-items').innerHTML,/正在提交/));resolveAlertRetry({accepted:true,message:'合成查询请求已受理，请查看进度。'});await retryAlert;
  check(()=>assert.equal(alertView.context.currentView,'family'));check(()=>assert.equal(alertView.nodes.get('modal').open,true));check(()=>assert.equal(alertView.nodes.get('attention-details').open,true));check(()=>assert.match(alertView.toasts.at(-1),/已受理/));check(()=>assert.doesNotMatch(alertView.nodes.get('attention-items').innerHTML,/正在提交/));
  const previousConnects=alertView.connectedIds.length;alertView.context.state.attention={schema_version:1,items:[]};await alertView.UI.handleAttentionAction('alert-login','login');check(()=>assert.equal(alertView.connectedIds.length,previousConnects));check(()=>assert.match(alertView.toasts.at(-1),/提示已更新/));
  alertView.context.state.attention={schema_version:1,items:[alertItem('alert-query')]};alertView.UI.renderRefreshStatus();check(()=>assert.equal(alertView.nodes.get('pickup-account-issue').classList.contains('hidden'),true));check(()=>assert.match(alertView.nodes.get('attention-intro').textContent,/可能漏查新件/));
  alertView.context.state.attention={schema_version:1,items:[alertItems[2]]};alertView.UI.renderRefreshStatus();check(()=>assert.equal(alertView.nodes.get('attention-center').dataset.tone,'info'));check(()=>assert.equal(alertView.nodes.get('attention-count').textContent,'暂无需处理'));check(()=>assert.equal(alertView.nodes.get('attention-summary').textContent,'查看查询说明（1 个账号）'));check(()=>assert.equal(alertView.nodes.get('pickup-account-issue').classList.contains('hidden'),true));
  const escapedAlert=makeContext([]);escapedAlert.context.state.accounts=alertAccounts;escapedAlert.context.state.attention={schema_version:1,items:[alertItem('alert-query',{title:'<img src=x onerror=SYNTHETIC()>',reason:'<script>SYNTHETIC()</script>'})]};escapedAlert.UI.renderRefreshStatus();check(()=>assert.match(escapedAlert.nodes.get('attention-items').innerHTML,/&lt;img/));check(()=>assert.doesNotMatch(escapedAlert.nodes.get('attention-items').innerHTML,/<img|<script/));
  const failedAlert=makeContext([]);failedAlert.context.state.accounts=alertAccounts;failedAlert.context.state.attention={schema_version:1,items:[alertItem('alert-query')]};const beforeFailedAlert=JSON.stringify(failedAlert.context.state);failedAlert.setHandler(async()=>{throw Error('合成查询请求失败，已有包裹保留');});await failedAlert.UI.handleAttentionAction('alert-query','retry');check(()=>assert.equal(JSON.stringify(failedAlert.context.state),beforeFailedAlert));check(()=>assert.match(failedAlert.toasts.at(-1),/已有包裹保留/));
  check(()=>assert.equal(alertView.calls.some(call=>call.url==='/api/sync'||/sms|\/qr|browser/.test(call.url)),false));

  // A small set of query sessions must not erase the family address book or
  // change preserved source facts. Account rows are controlled by enabled,
  // while source lookup deliberately retains all account metadata.
  const slimPhones=Array.from({length:15},(_,i)=>({id:'slim-phone-'+i,owner:'合成家人'+i,phone:'19900000'+String(i).padStart(3,'0'),connections:[]}));
  const slim=makeContext(slimPhones),slimRows=[];
  for(const [provider,count]of [['cainiao',12],['fengchao',13],['jd',11],['pdd',11]])for(let i=0;i<count;i++)slimRows.push({id:'slim-'+provider+'-'+i,phone_id:slimPhones[i].id,provider,label:'合成'+provider+i,owner:slimPhones[i].owner,enabled:provider==='fengchao'||i<2,has_credentials:true,status:'ready',login_state:{kind:'authenticated'}});
  slim.context.state.accounts=slimRows;slim.context.state.providers=['cainiao','fengchao','jd','pdd'];
  const slimSnapshot=JSON.stringify(slim.context.state);slim.UI.renderPhones();const slimHtml=slim.nodes.get('phone-list').innerHTML;
  check(()=>assert.equal(L.activeAccounts(slimRows).length,19));check(()=>assert.equal(L.pausedAccounts(slimRows).length,28));check(()=>assert.equal(slim.context.state.accounts.length,47));
  check(()=>assert.equal((slimHtml.match(/class="account-card phone-card"/g)||[]).length,15));
  for(const provider of ['cainiao','jd','pdd'])check(()=>assert.equal((slimHtml.match(new RegExp('data-provider="'+provider+'"','g'))||[]).length,2));
  check(()=>assert.equal((slimHtml.match(/class="family-platform-button/g)||[]).length,21)); // 15 FC entrances + six main sessions.
  check(()=>assert.equal(slim.nodes.get('family-query-accounts').textContent,'查询账号 · 19'));
  check(()=>assert.match(slimHtml,/家人号码用于收件归类，查询账号在上方统一管理/));
  check(()=>assert.equal(JSON.stringify(slim.context.state),slimSnapshot));
  slim.UI.manageQueryAccounts();check(()=>assert.match(slim.context.modalHtml,/启用 <strong>19<\/strong>/));check(()=>assert.match(slim.context.modalHtml,/已停用 <strong>28<\/strong>/));
  check(()=>assert.match(slim.context.modalHtml,/京东、拼多多目前查询主号购物订单，亲友收件清单尚未接入/));check(()=>assert.match(slim.context.modalHtml,/<details class="query-coverage-scope"><summary>覆盖范围/));
  check(()=>assert.match(slim.context.modalHtml,/<details class="paused-query-accounts"><summary>已停用账号/));check(()=>assert.doesNotMatch(slim.context.modalHtml,/<details class="paused-query-accounts" open/));
  check(()=>assert.equal((slim.context.modalHtml.match(/class="query-account-row/g)||[]).length,47));
  check(()=>assert.doesNotMatch(slim.context.modalHtml,/data-action="connect"|data-action="sync-account"|data-action="import"/));
  check(()=>assert.equal(slim.calls.length,0));
  const legacyScopeAccounts=slim.context.state.accounts;
  slim.context.state.accounts=legacyScopeAccounts.map(account=>account.provider==='pdd'&&account.enabled?{...account,source_scope_revision:2,source_scopes:scopedAccount.source_scopes}:account);
  slim.UI.manageQueryAccounts();check(()=>assert.match(slim.context.modalHtml,/覆盖范围与查询来源/));check(()=>assert.match(slim.context.modalHtml,/拼多多已启用物流助手/));check(()=>assert.match(slim.context.modalHtml,/首屏，非全量/));check(()=>assert.match(slim.context.modalHtml,/独立京东快递 App 的亲友清单尚未接入/));check(()=>assert.equal(slim.calls.length,0));
  slim.context.state.accounts=legacyScopeAccounts;
  const pausedSl=slimRows.find(a=>a.id==='slim-jd-6');pausedSl.status='auth_expired';pausedSl.login_state={kind:'expired'};
  check(()=>assert.equal(L.filterFamilyByConnection(slimPhones,slimRows,'attention').length,0));check(()=>assert.equal(L.loginState(pausedSl).kind,'expired'));
  slim.UI.manageFamilyAccount(pausedSl.id);check(()=>assert.match(slim.context.modalHtml,/已停用/));check(()=>assert.match(slim.context.modalHtml,/保存的登录状态：登录失效/));
  check(()=>assert.match(slim.context.modalHtml,/恢复查询/));check(()=>assert.match(slim.context.modalHtml,/查看历史记录/));check(()=>assert.doesNotMatch(slim.context.modalHtml,/data-action="connect"|data-action="sync-account"|data-action="import"/));
  const oldHistory={id:'only-history',title:'合成历史商品完整名称',status:'pending',carrier:'合成快递',tracking_number:'SYNTHETIC-HISTORY',pickup_code:'SYNTHETIC-OLD-CODE',history_only:true,current_pickup:false,events:[{time:'2026-01-02 03:04:05',text:'合成旧代收节点'}],order_events:[{time:'2026-01-01 01:02:03',text:'合成历史仓库订单节点'}]};
  const beforeHistory=JSON.stringify(slim.context.state);slim.setHandler(async()=>({history_only:true,account_id:pausedSl.id,parcels:[oldHistory],orders:[]}));await slim.UI.showAccountHistory(pausedSl.id);
  check(()=>assert.equal(slim.calls.at(-1).url,'/api/accounts/slim-jd-6/history'));check(()=>assert.equal(slim.calls.at(-1).method,'GET'));
  check(()=>assert.match(slim.context.modalHtml,/不代表当前仍待取/));check(()=>assert.match(slim.context.modalHtml,/合成历史商品完整名称/));check(()=>assert.match(slim.context.modalHtml,/历史取件码（仅供核对）/));check(()=>assert.match(slim.context.modalHtml,/2026-01-02 03:04:05/));check(()=>assert.match(slim.context.modalHtml,/合成历史仓库订单节点/));check(()=>assert.match(slim.context.modalHtml,/2026-01-01 01:02:03/));
  check(()=>assert.doesNotMatch(slim.context.modalHtml,/copy-pickup-code|data-action="collected"|data-action="undo"/));check(()=>assert.equal(JSON.stringify(slim.context.state),beforeHistory));
  slim.setHandler(async()=>({history_only:true,account_id:'other-account',parcels:[oldHistory],orders:[]}));await slim.UI.showAccountHistory(pausedSl.id);check(()=>assert.match(slim.context.modalHtml,/历史记录格式暂不能识别/));check(()=>assert.equal(JSON.stringify(slim.context.state),beforeHistory));
  let finishHistory;slim.setHandler(()=>new Promise(resolve=>{finishHistory=resolve;}));const lateHistory=slim.UI.showAccountHistory(pausedSl.id);slim.context.closeModal();finishHistory({history_only:true,account_id:pausedSl.id,parcels:[oldHistory],orders:[]});await lateHistory;check(()=>assert.equal(slim.nodes.get('modal').open,false));check(()=>assert.equal(JSON.stringify(slim.context.state),beforeHistory));
  const suspended=sampleParcel({id:'suspended-code',status:'pending',tracking_number_complete:true,absent:false,manual_collected:false,pickup_code:'SYNTHETIC-LATEST-CODE',query_suspended:true,query_suspended_message:'来源已停用，显示上次物流；待启用账号核对。',trace_available:false,pickup_code_needs_review:true,sources:[{provider:'cainiao',account_id:pausedSl.id,query_suspended:true,seen_at:'2026-10-20T08:00:00Z'}]});
  check(()=>assert.equal(L.displayPickupCode(suspended),true));check(()=>assert.match(L.pickupWarning(suspended),/来源已停用/));check(()=>assert.equal(L.pickupWarning({...suspended,status:'collected'}),''));
  check(()=>assert.match(slim.UI.pickupHomeCard(suspended),/SYNTHETIC-LATEST-CODE/));check(()=>assert.match(slim.UI.pickupHomeCard(suspended),/来源已停用/));
  slim.context.state.parcels=[suspended];const callsBeforeCache=slim.calls.length;slim.UI.detail(suspended.id);await slim.advance(1);check(()=>assert.equal(slim.calls.length,callsBeforeCache));check(()=>assert.doesNotMatch(slim.context.modalHtml,/id="trace-parcel"/));check(()=>assert.match(slim.context.modalHtml,/上次取件码 · 当前状态待核对/));check(()=>assert.match(slim.context.modalHtml,/2026-10-20 16:00:00/));
  const sourceConfirmed={...suspended,query_suspended:false,trace_available:true,id:'active-code'};slim.context.state.parcels=[sourceConfirmed];slim.UI.detail(sourceConfirmed.id,undefined,{autoTrace:false});check(()=>assert.doesNotMatch(slim.context.modalHtml,/来源已停用 · 上次取件码/));check(()=>assert.match(slim.context.modalHtml,/id="trace-parcel"/));
  check(()=>assert.equal(slim.calls.some(call=>/\/sync$|\/sms$|\/qr$|\/browser$/.test(call.url)),false));


  // Product23 display partition is read-only; old active inventory is never age-hidden.
  {
    const display=(kind,label='合成分类',reason='合成受控展示依据')=>({kind,label,reason});
    const transit={id:'synth-transit-current',status:'in_transit',tracking_number:'SYNTHETIC-WAYBILL',events:[{time:'2010-01-01T00:00:00Z',text:'合成很旧但仍启用的运输'}]};
    const history={...transit,id:'synth-transit-history',query_suspended:true,logistics_display:display('history')};
    const order={...transit,id:'synth-transit-order',tracking_number:'',logistics_display:display('order')};
    const pending=sampleParcel({id:'synth-very-old-ready',status:'pending',pickup_code:'SYNTHETIC-READY',location:'合成门店',events:transit.events,logistics_display:display('history'),query_suspended:false});
    const rows=[transit,history,order,pending],before=JSON.stringify(rows);
    check(()=>assert.equal(L.filterParcels(rows,{status:'in_transit'}).length,1));
    check(()=>assert.equal(L.filterParcels(rows,{status:'transit_history'}).length,1));
    check(()=>assert.equal(L.filterParcels(rows,{status:'all'}).length,4));
    check(()=>assert.equal(L.filterParcels(rows,{status:'pending'}).length,1));
    check(()=>assert.equal(L.logisticsDisplay(pending).kind,'none'));
    check(()=>assert.equal(L.logisticsDisplay({...transit,query_suspended:'true'}).kind,'current'));
    check(()=>assert.equal(L.logisticsDisplay({...transit,query_suspended:true}).kind,'history'));
    for(const malformed of [[],null,true,{},display('none'),display('future'),display('history',3),display('history',''),display('history','x'.repeat(81)),display('order','合成',3),display('history','合成','x'.repeat(241))]){
      check(()=>assert.equal(L.logisticsDisplay({...transit,logistics_display:malformed}).kind,'current'));
      check(()=>assert.equal(L.logisticsDisplay({...history,logistics_display:malformed}).kind,'history'));
    }
    check(()=>assert.equal(L.orderDisplayRows([{...order,record_kind:'order'}],rows).length,1));
    check(()=>assert.equal(JSON.stringify(rows),before));
    const view=makeContext([{id:'synth-person',owner:'合成家人',phone:'19900000001'}]);
    view.context.$=selector=>view.nodes.get(selector.slice(1));view.context.selected='in_transit';
    vm.runInContext(appSource.slice(appSource.indexOf('function renderParcels('),appSource.indexOf('function healthText(')),view.context);
    const many=Array.from({length:95},(_,i)=>({...transit,id:'synthetic-page-'+i,title:'合成商品完整标题 '+i}));view.context.state.parcels=many;
    view.context.renderParcels();check(()=>assert.equal((view.nodes.get('parcel-list').innerHTML.match(/<article\b/g)||[]).length,40));
    check(()=>assert.match(view.nodes.get('parcel-list').innerHTML,/还有 55 件/));
    view.context.renderParcels.limit+=40;view.context.renderParcels();check(()=>assert.equal((view.nodes.get('parcel-list').innerHTML.match(/<article\b/g)||[]).length,80));
    view.context.renderParcels();check(()=>assert.equal((view.nodes.get('parcel-list').innerHTML.match(/<article\b/g)||[]).length,80));
    view.nodes.get('search').value='完整标题 9';view.context.renderParcels();check(()=>assert.equal(view.context.renderParcels.limit,40));
    check(()=>assert.doesNotMatch(view.context.parcelCard(transit),/class="pickup-panel/));
    check(()=>assert.match(view.context.parcelCard(pending),/class="pickup-panel/));
    view.context.state.parcels=[pending,{...pending,id:'synth-other-place',location:'合成另一个门店',recipient_phone_ids:['other']}];view.nodes.get('pickup-home-place').value=pending.location;view.nodes.get('pickup-home-phone').value='synth-person';
    let navigated='';view.context.navigate=next=>{navigated=next;};view.context.showPickupRelated('review');
    check(()=>assert.equal(navigated,'logistics'));check(()=>assert.equal(view.context.selected,'review'));check(()=>assert.equal(view.nodes.get('pickup-place-filter').value,pending.location));check(()=>assert.equal(view.nodes.get('phone-filter').value,'synth-person'));
    view.UI.filterSummary(1);check(()=>assert.match(view.nodes.get('logistics-context').innerHTML,/当前范围/));check(()=>assert.match(view.nodes.get('logistics-context').innerHTML,/合成家人/));
    const home=makeContext([]);home.context.state.parcels=[pending,{...pending,id:'synth-place-two',location:'合成另一个门店'}];home.UI.renderPickupHome();
    check(()=>assert.equal((home.nodes.get('pickup-place-chips').innerHTML.match(/data-action="pickup-place"/g)||[]).length,3));
    check(()=>assert.match(home.nodes.get('pickup-place-chips').innerHTML,/aria-pressed="true"[^>]*><span>全部<\/span><strong>2<\/strong>/));
    home.UI.setPickupMode('compact');check(()=>assert.equal(home.nodes.get('pickup-list').dataset.presentation,'compact'));check(()=>assert.equal(home.stored.get('family-parcel-pickup-view'),'compact'));
    home.UI.setPickupMode('cards');check(()=>assert.equal(home.nodes.get('pickup-mode-cards').attributes['aria-pressed'],'true'));
  }
  // Refresh feedback belongs to the accepted task, not a snapshot timestamp.
  {
    const ready=sampleParcel({id:'synth-delta-ready',status:'pending',pickup_code:'SYNTHETIC-READY'}),moving={id:'synth-delta-moving',status:'in_transit',events:[{time:'2026-10-28T00:00:00Z',text:'合成运输中'}]},signed={id:'synth-delta-taken',status:'pending',pickup_code:'SYNTHETIC-OLD'};
    const original=[ready,moving,signed],index=L.parcelBusinessIndex(original),unchanged=original.map(p=>({...p,seen_at:'2030-01-01T00:00:00Z',title:'仅标题变化',location_display:'仅手工地点分组变化'}));
    check(()=>assert.equal(L.refreshBusinessChanges(index,unchanged).changed,0));
    check(()=>assert.equal(L.refreshBusinessChanges(index,[]).taken,0));
    const changed=[ready,{...moving,events:[...moving.events,{time:'2026-10-28T01:00:00Z',text:'合成到站'}]},{...signed,status:'collected'},sampleParcel({id:'synth-delta-new',status:'pending',pickup_code:'SYNTHETIC-NEW'})];
    const delta=L.refreshBusinessChanges(index,changed);check(()=>assert.equal(delta.added,1));check(()=>assert.equal(delta.taken,1));check(()=>assert.equal(delta.changed,1));
    check(()=>assert.equal(L.refreshBusinessChanges(index,[{...ready,manual_collected:true,status:'collected'}]).taken,0));
    check(()=>assert.equal(L.refreshBusinessChanges(L.parcelBusinessIndex([{...ready,manual_collected:true}]),[ready]).added,0));
    const view=makeContext([]);view.context.state={...view.context.state,generated_at:'2026-10-28T00:00:00Z',parcels:original};
    view.setHandler(async()=>({accepted:true,status:'started',refresh:{id:'synth-owned-task'}}));await view.UI.requestRefresh();
    view.UI.renderRefreshStatus({...view.context.state,parcels:changed,refresh:{id:'synth-owned-task',state:'running',total:2,completed:1}});
    check(()=>assert.match(view.nodes.get('refresh-changes').textContent,/已返回结果.*新增待取 1.*已签收 \/ 已取 1.*物流变化 1/));
    view.UI.renderRefreshStatus({...view.context.state,parcels:changed,refresh:{id:'synth-owned-task',state:'completed',total:2,completed:2,failed:1}});
    check(()=>assert.match(view.nodes.get('refresh-changes').textContent,/本轮结果/));check(()=>assert.match(view.nodes.get('pickup-sync-state').textContent,/1 个未成功/));
    const terminalChanges=view.nodes.get('refresh-changes').textContent;view.UI.renderRefreshStatus({...view.context.state,parcels:original,refresh:{id:'synth-owned-task',state:'completed',total:2,completed:2}});check(()=>assert.equal(view.nodes.get('refresh-changes').textContent,terminalChanges));
    view.UI.renderRefreshStatus({...view.context.state,refresh:{id:'synth-other-task',state:'running',total:2,completed:0}});check(()=>assert.equal(view.nodes.get('refresh-changes').classList.contains('hidden'),true));
    for(const response of [{accepted:false,status:'coalesced',coalesced:true,refresh:{id:'synth-coalesced'}},{accepted:false,status:'cooldown',refresh:{id:'synth-cooldown'}}]){
      const unowned=makeContext([]);unowned.context.state={...unowned.context.state,generated_at:'2026-10-28T00:00:00Z',parcels:original};unowned.setHandler(async()=>response);await unowned.UI.requestRefresh();
      unowned.UI.renderRefreshStatus({...unowned.context.state,parcels:changed,refresh:{id:response.refresh.id,state:'completed'}});check(()=>assert.equal(unowned.nodes.get('refresh-changes').textContent,''));
    }
    const fresh=makeContext([]);fresh.setHandler(async()=>({accepted:true,status:'started',refresh:{id:'synth-first-task'}}));await fresh.UI.requestRefresh();fresh.UI.renderRefreshStatus({...fresh.context.state,parcels:changed,refresh:{id:'synth-first-task',state:'completed'}});check(()=>assert.equal(fresh.nodes.get('refresh-changes').textContent,''));
  }


  // Limited pagination labels require same-round controlled evidence, never a guess.
  {
    const limited=JSON.parse(JSON.stringify(compoundAccount));limited.source_scopes[0].message='收件清单本轮30条（分页观察，非全量）。';
    check(()=>assert.match(L.queryCoverageText([limited]),/有限分页，非全量/));
    const limitedAssessment=L.pickupSourceAssessment(compoundRecord,[limited]);check(()=>assert.match(L.verifiedPickupNote(limitedAssessment),/有限分页，非全量/));
    for(const message of ['',null,3,'分页已完整','收件清单本轮301条（分页观察，非全量）。','收件清单本轮30条（未知方式，非全量）。']){
      const unknown=JSON.parse(JSON.stringify(limited));unknown.source_scopes[0].message=message;
      check(()=>assert.doesNotMatch(L.queryCoverageText([unknown]),/最近取得有限分页|最近取得首屏/));
      check(()=>assert.equal(L.verifiedPickupNote(L.pickupSourceAssessment(compoundRecord,[unknown])),'当前取件码已核对 · 其他查询范围未查全'));
    }
    const changedRound=JSON.parse(JSON.stringify(limited));changedRound.source_scopes[0].last_attempt='2026-10-26T13:00:00+00:00';check(()=>assert.doesNotMatch(L.queryCoverageText([changedRound]),/最近取得有限分页/));
    const unknown=sampleParcel({id:'synthetic-review-unknown',status:'unknown',location:'合成核对门店',recipient_phone_ids:['synthetic-review-person']});
    const exception={...unknown,id:'synthetic-review-exception',status:'exception'},reviewRows=[unknown,exception,{...unknown,id:'synthetic-foreign-place',location:'合成其他门店'}];
    const reviewFilters={place:'合成核对门店',phoneId:'synthetic-review-person'};
    check(()=>assert.equal(L.pickupHomeModel(reviewRows,reviewFilters).review.length,L.filterParcels(reviewRows,{...reviewFilters,status:'review'}).length));
    const badgeView=makeContext([]);check(()=>assert.match(badgeView.context.parcelCard(sampleParcel({status:'in_transit',events:[{time:'2026-10-28 12:00',text:'合成正在派件',stage:'派件中',stage_origin:'source'}]})),/class="pill transit-stage-badge">派件中/));
  }
  // A poll returning the preceding task must not consume the pending task binding.
  {
    const view=makeContext([]),ready=sampleParcel({id:'synth-bound-ready',status:'pending',pickup_code:'1-1-1'});
    view.context.state={...view.context.state,generated_at:'2026-10-28T00:00:00Z',parcels:[]};
    view.setHandler(async()=>({accepted:true,status:'started',refresh:{id:'synth-new-bound'}}));await view.UI.requestRefresh();
    view.UI.renderRefreshStatus({...view.context.state,parcels:[ready],refresh:{id:'synth-old-bound',state:'completed'}});check(()=>assert.equal(view.nodes.get('refresh-changes').classList.contains('hidden'),true));
    view.UI.renderRefreshStatus({...view.context.state,parcels:[ready],refresh:{id:'synth-new-bound',state:'running'}});check(()=>assert.match(view.nodes.get('refresh-changes').textContent,/新增待取 1/));
    view.setHandler(async()=>({accepted:false,status:'coalesced',coalesced:true,refresh:{id:'synth-new-bound',state:'running'}}));await view.UI.requestRefresh();
    view.UI.renderRefreshStatus({...view.context.state,parcels:[ready],refresh:{id:'synth-new-bound',state:'completed'}});check(()=>assert.match(view.nodes.get('refresh-changes').textContent,/新增待取 1/));
    await view.advance(600001);view.UI.renderRefreshStatus({...view.context.state,parcels:[ready],refresh:{id:'synth-new-bound',state:'completed'}});check(()=>assert.equal(view.nodes.get('refresh-changes').classList.contains('hidden'),true));
  }
  console.log(JSON.stringify({synthetic_checks:checks,status:'passed',network_calls:0,browser_operations:0}));
})().catch(error=>{console.error(error.stack);process.exitCode=1;});

