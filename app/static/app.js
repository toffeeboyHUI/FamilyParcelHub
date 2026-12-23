'use strict';
const $ = s => document.querySelector(s);
const names = {cainiao:'菜鸟', fengchao:'丰巢', jd:'京东', pdd:'拼多多'};
const statusNames = {pending:'等待取件', in_transit:'正在路上', collected:'已签收 / 已取', unknown:'状态待核对', exception:'物流异常'};
let state = {accounts:[], parcels:[], phones:[], orders:[], providers:[], counts:{}}, selected='in_transit', currentView='parcels', qrTimer=null, toastTimer=null, modalCleanup=null;
const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function timeText(value){if(!value)return '尚未成功查询'; const d=new Date(value); return Number.isNaN(d.getTime())?String(value):d.toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});}
function toast(text){$('#toast').textContent=text;$('#toast').classList.add('show');clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('#toast').classList.remove('show'),3800);}
async function api(path,body,method,signal){
  const options={method:method||(body===undefined?'GET':'POST'),credentials:'same-origin',headers:{}};
  if(signal)options.signal=signal;
  if(body!==undefined){options.headers['Content-Type']='application/json';options.body=JSON.stringify(body);}
  const r=await fetch(path,options);let result;try{result=await r.json();}catch{throw new Error('服务返回异常，请稍后重试');}
  if(signal?.aborted)throw new DOMException('登录窗口已关闭','AbortError');
  if(!r.ok){if(r.status===401&&path!=='/api/session'&&path!=='/api/dashboard')showLogin();const error=new Error(typeof result.detail==='string'?result.detail:'请求未完成，请检查输入');error.rowErrors=Array.isArray(result.row_errors)?result.row_errors:[];error.status=r.status;throw error;}
  return result;
}
function showLogin(){if($('#modal').open)closeModal();$('#application').classList.add('hidden');$('#login-screen').classList.remove('hidden');}
async function boot(){try{await api('/api/local-session',{});}catch{}try{await load();$('#login-screen').classList.add('hidden');$('#application').classList.remove('hidden');window.FamilyParcelUI?.loadAndroidRelease();}catch{if(dashboardReadProblem!=='auth'){$('#login-screen').classList.add('hidden');$('#application').classList.remove('hidden');$('#pickup-sync-state').textContent='尚未取得 NAS 清单，请检查连接后重试';renderDashboardReadNotice();}}}
let dashboardSequence=0,appliedDashboardSequence=0,latestDashboardTime=null,dashboardReadProblem='';
const terminalRefreshes=new Map();
function beginDashboardRead(){return ++dashboardSequence;}
function renderDashboardReadNotice(){
  const notice=$('#connection-read-notice');if(!notice)return;
  const reasons={network:'连接 NAS 失败，请检查当前网络或远程连接。',auth:'当前网页访问授权已失效，请重新进入。',service:'NAS 服务暂时未能返回清单，请稍后重试。',response:'本次返回的清单无法读取，已有包裹保留。',older:'本次取得的清单较旧，已保留当前较新的包裹。'};
  notice.classList.toggle('hidden',!dashboardReadProblem);
  notice.textContent=dashboardReadProblem?`${reasons[dashboardReadProblem]}${state.generated_at?' 正在显示 '+timeText(state.generated_at)+' 的清单。':''}`:'';
}
function dashboardReadFailed(error,sequence){
  if(sequence!==dashboardSequence||sequence<appliedDashboardSequence)return false;
  dashboardReadProblem=error?.status===401?'auth':error?.status>=500?'service':error instanceof TypeError?'network':'response';renderDashboardReadNotice();return true;
}
function applyDashboardSnapshot(snapshot,sequence=beginDashboardRead()){
  if(!snapshot||!Array.isArray(snapshot.accounts)||!Array.isArray(snapshot.phones)||!Array.isArray(snapshot.parcels))throw new Error('清单数据暂未完整返回，保留已有记录。');
  if(sequence<appliedDashboardSequence)return false;
  const stamp=typeof snapshot.generated_at==='string'&&/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})$/.test(snapshot.generated_at)?Date.parse(snapshot.generated_at):NaN;
  if(Number.isFinite(stamp)&&latestDashboardTime!==null&&stamp<latestDashboardTime){if(sequence===dashboardSequence){dashboardReadProblem='older';renderDashboardReadNotice();}return false;}
  const refresh=snapshot.refresh,id=refresh?.id;
  if(typeof id==='string'&&/^[A-Za-z0-9_-]{1,100}$/.test(id)){
    const previous=terminalRefreshes.get(id);
    if(previous&&['queued','running'].includes(refresh.state))snapshot={...snapshot,refresh:{...previous}};
    else if(['completed','failed'].includes(refresh.state)){
      terminalRefreshes.delete(id);terminalRefreshes.set(id,{...refresh});
      while(terminalRefreshes.size>32)terminalRefreshes.delete(terminalRefreshes.keys().next().value);
    }
  }
  if(Number.isFinite(stamp))latestDashboardTime=stamp;
  appliedDashboardSequence=sequence;state=snapshot;dashboardReadProblem='';render();return true;
}
async function load(){const sequence=beginDashboardRead();try{const snapshot=await api('/api/dashboard');return applyDashboardSnapshot(snapshot,sequence);}catch(error){if(dashboardReadFailed(error,sequence)&&error?.status===401){showLogin();$('#login-error').textContent='网页访问授权已失效，请重新进入；已有包裹仍保存在 NAS。';}throw error;}}
let backgroundDashboardInFlight=false;
async function pollDashboardInBackground(){
  if(document.hidden===true||document.visibilityState==='hidden'||$('#application').classList.contains('hidden')||backgroundDashboardInFlight)return false;
  backgroundDashboardInFlight=true;
  try{await load();return true;}catch{return false;}finally{backgroundDashboardInFlight=false;}
}
function render(){
  window.FamilyParcelUI.renderRefreshStatus(state);
  const owner=$('#owner-filter').value, options=[...new Set([...state.parcels,...(state.orders||[])].map(p=>p.owner).filter(Boolean))];$('#owner-filter').innerHTML='<option value="">全家人</option>'+options.map(o=>`<option>${escapeHtml(o)}</option>`).join('');$('#owner-filter').value=options.includes(owner)?owner:'';
  const orderCount=$('#order-filter-count');if(orderCount)orderCount.textContent=window.FamilyParcelLogic.orderDisplayRows(state.orders,state.parcels).length;renderPickup();renderParcels();renderAccounts();renderPhones();window.FamilyParcelUI?.refreshPhoneVisibility();window.FamilyParcelUI?.refreshOpenDetail();renderDashboardReadNotice();
}
function renderPickup(){window.FamilyParcelUI?.renderPickupHome();}
function renderParcels(){
  $('#search').placeholder=selected==='orders'?'搜索订单号、家人、商品':'搜索单号、家人、取件点';
  window.FamilyParcelUI?.refreshPickupFilters(selected==='orders');
  if(selected==='orders'){window.FamilyParcelUI?.renderOrders();return;}
  const logic=window.FamilyParcelLogic,filters=window.FamilyParcelUI.parcelFilters();
  const parcels=logic.filterParcels(state.parcels,{...filters,status:selected==='historical'?'all':selected}).filter(p=>selected!=='historical'||logic.pickupRecord(p));
  window.FamilyParcelUI.filterSummary(parcels.length);
  $('#filters').querySelectorAll('button').forEach(b=>b.classList.toggle('selected',b.dataset.filter===selected));
  const host=$('#parcel-list');
  const listKey=JSON.stringify([selected,filters]);if(renderParcels.listKey!==listKey){renderParcels.listKey=listKey;renderParcels.limit=40;}const limit=renderParcels.limit||40;
  if(!parcels.length){const connected=state.accounts.some(a=>a.last_success),active=!!(filters.owner||filters.search||filters.phoneId||filters.type||filters.place),emptyTitles={in_transit:'暂时没有正在跟进的在途包裹',transit_history:'暂无历史或停查运输记录',collected:'暂时没有已签收或已取记录',historical:'暂无收件记录',review:'暂无需要核对的物流记录',pending:'本次未查到明确待取'};host.innerHTML=`<div class="empty"><div class="empty-icon" aria-hidden="true">◇</div><h3>${active?'没有符合筛选的记录':connected||state.parcels.length?emptyTitles[selected]||'暂时没有包裹记录':'先连接一个平台账号'}</h3><p>${active?'清除筛选，查看此分类的其他记录。':connected||state.parcels.length?'这里显示平台已取得的物流；来源状态和查询时间可在详情中核对。':'到「家人」连接平台，授权后统一查看真实包裹。'}</p><button class="secondary" data-action="${active?'reset-pickup-filters':'open-accounts'}">${active?'清除筛选':'查看平台账号'}</button></div>`;return;}
  const historyOpen=host.querySelector('.historical-pending')?.open===true,historical=selected==='pending'?parcels.filter(p=>logic.historicalPending(p)):[],current=selected==='pending'?parcels.filter(p=>!logic.historicalPending(p)):parcels;
  const groupsMarkup=records=>{
    if(selected==='collected')return logic.completedGroups(records).map(group=>`<div class="station-group completion-day-group" data-completion-day="${escapeHtml(group.key)}"><h2 class="station-title">${escapeHtml(group.label)} <small>${group.records.length} 件</small></h2>${group.records.map(parcelCard).join('')}</div>`).join('');
    const groups=new Map();for(const p of records){const key=selected==='pending'?(logic.locationName(p)||'取件地点待补充'):'包裹清单';if(!groups.has(key))groups.set(key,[]);groups.get(key).push(p);}
    return [...groups].map(([location,items])=>`<div class="station-group"><h2 class="station-title">⌖ ${escapeHtml(location)} <small>${items.length} 件</small></h2>${items.map(parcelCard).join('')}</div>`).join('');
  };
  const visible=current.slice(0,limit),historicalVisible=historical.slice(0,Math.max(0,limit-visible.length));
  host.innerHTML=(selected==='transit_history'?'<p class="info-note">这里保留已停查来源的上次运输记录，不代表包裹目前仍在运输。原始状态没有改成已取，全部包裹中仍可查询。</p>':'')+groupsMarkup(visible)+(historical.length?`<details class="historical-pending"${historyOpen?' open':''}><summary>历史待核对 <strong>${historical.length} 件</strong><span>最新有效物流时间超过 30 天，展开核对</span></summary><p class="hint">平台状态仍是待取，未按时间推断已经取走。旧码是否可用需到平台核对；全部包裹及详情保留原始记录。</p>${groupsMarkup(historicalVisible)}</details>`:'')+(parcels.length>limit?`<button type="button" class="secondary logistics-load-more" data-action="more-logistics">再看 40 件 · 还有 ${parcels.length-limit} 件</button>`:'');
}
function parcelCard(p){
  const logic=window.FamilyParcelLogic,sourceRows=(Array.isArray(p.sources)?p.sources:[]).filter(source=>source&&typeof source==='object'),sources=[...new Set(sourceRows.map(s=>s.provider).filter(Boolean))],historical=logic.historicalPending(p),pickupWarning=historical?'较早的待取记录，当前是否已取尚未确认；历史取件码请到详情核对。':logic.pickupWarning(p);
  const identified=sourceRows.every(source=>typeof source.account_id==='string'&&source.account_id.trim()),accountCount=new Set(sourceRows.filter(source=>typeof source.account_id==='string'&&source.account_id.trim()).map(source=>source.account_id)).size;
  const mergedLabel=sourceRows.length>1?(identified&&accountCount>1?`${accountCount} 个账号合并`:`${sourceRows.length} 个来源合并`):'';
  const display=logic.logisticsDisplay(p),action=logic.pickupAction(p),displayStatus=display.kind==='history'?'上次运输状态 · 来源已停查':display.kind==='order'?'下单记录 · 待物流':action.kind==='records_only'?'收件记录':action.kind==='review'?'状态待核对':statusNames[p.status]||'状态待核对';
  const events=logic.timelineEntries(p.events),event=logic.currentTransportEvent(p),last=event?.text||p.status_raw,attention=logic.pickupAttention(p),hasCode=logic.displayPickupCode(p),codeLabel=action.kind==='records_only'?'历史取件码':action.kind==='review'?'上次取件码 · 待核对':p.pickup_code_needs_review?'最后有效码 · 待核对':'取件码',sourceOnly=logic.pickupSourceAssessment(p,state.accounts).sourceOnly;
  const compactTransit=p.status==='in_transit'&&!hasCode&&!attention,transitStage=compactTransit?[...new Set(logic.eventStages(event).map(item=>item.stage))].join(' / '):'';
  return `<article class="parcel-card${attention?' parcel-retained':''}${compactTransit?' parcel-compact':''}"><div class="parcel-main"><div class="parcel-badges"><span class="parcel-state" data-state="${escapeHtml(p.status)}">${escapeHtml(displayStatus)}</span>${p.manual_collected?'<span class="pill">本人确认已取</span>':''}${sources.map(s=>`<span class="pill ${['cainiao','fengchao','jd','pdd'].includes(s)?s:''}">${escapeHtml(names[s]||s)}</span>`).join('')}${mergedLabel?`<span class="pill merged-sources">${escapeHtml(mergedLabel)}</span>`:''}${transitStage?`<span class="pill transit-stage-badge">${escapeHtml(transitStage)}</span>`:''}${historical?'<span class="pill warning">历史待核对</span>':action.kind!=='records_only'&&p.status!=='collected'&&p.needs_review?sourceOnly?'<span class="pill source-scope-pill">部分来源未查全</span>':'<span class="pill warning">需要核对</span>':''}</div><div class="parcel-top"><h3>${escapeHtml(p.title||p.carrier||'待核对包裹')}</h3></div><div class="parcel-facts">${window.FamilyParcelUI.parcelIdentityMarkup(p)}<span class="parcel-waybill"><strong>${escapeHtml(p.carrier||'承运商待确认')}</strong>${p.tracking_number?' · '+escapeHtml(p.tracking_number):''}</span></div>
  ${window.FamilyParcelUI.transportStageMarkup(p,event)}<div class="parcel-latest">${escapeHtml(last||statusNames[p.status]||'状态待核对')}${p.absent?' · 本次列表未返回，保留待核对':''}${p.status_conflict?' · '+escapeHtml(p.status_conflict_message||'来源状态不一致'):''}</div>
  <div class="card-times"><div class="event-time">物流时间：<time>${escapeHtml(logic.timestampText(event?.time))}</time></div><div class="query-time">来源账号查询：<time>${escapeHtml(logic.timestampText(p.seen_at,'暂无来源账号查询时间'))}</time></div></div>
  ${window.FamilyParcelUI.pickupVerificationMarkup(p)}
  ${pickupWarning?`<p class="pickup-warning">${escapeHtml(pickupWarning)}</p>`:''}
  </div><div class="pickup-area">${compactTransit?'':`<div class="pickup-panel${attention?' pickup-retained':''}${historical?' pickup-historical':''}">${attention?`<div class="pickup-attention" role="status"><span aria-hidden="true">!</span>${escapeHtml(attention.label)}</div>`:''}${historical?'<span class="pickup-label">历史取件信息</span><strong class="pickup-empty">旧码需核对</strong>':hasCode?`<div class="pickup-label">${codeLabel}${p.pickup_code_conflict?' · 来源有差异':''}</div><div class="pickup-code">${escapeHtml(p.pickup_code)}</div>`:`<span class="pickup-label">${logic.currentPickup(p)?'待领取':action.kind==='records_only'?'历史收件记录':'取件状态'}</span><strong class="pickup-empty">${action.kind==='records_only'?'暂无当前待取证据':p.status==='pending'?'暂无取件码':escapeHtml(statusNames[p.status]||'待核对')}</strong>`}${window.FamilyParcelUI?.lockerClockMarkup?.(p)||''}${p.status==='pending'&&logic.locationName(p)?`<div class="pickup-place">${escapeHtml(logic.locationName(p))}</div>`:''}</div>`}<div class="card-actions"><button class="secondary" data-action="detail" data-id="${escapeHtml(p.id)}">${events.length?'物流详情 · '+events.length+' 条':'包裹详情'}</button>${p.status!=='collected'?`<button class="text-button" data-action="collected" data-id="${escapeHtml(p.id)}">标记已取</button>`:p.manual_collected?`<button class="text-button" data-action="undo" data-id="${escapeHtml(p.id)}">撤销标记</button>`:''}</div></div></article>`;
}
function resetPickupFilters(){for(const id of ['search','owner-filter','phone-filter','pickup-type-filter','pickup-place-filter','pickup-sort'])$('#'+id).value='';renderParcels();}
function showPickupRelated(kind){
  const place=$('#pickup-home-place').value,phone=$('#pickup-home-phone').value;
  for(const id of ['search','owner-filter','phone-filter','pickup-type-filter','pickup-place-filter','pickup-sort'])$('#'+id).value='';
  selected=kind;window.FamilyParcelUI.refreshPickupFilters(false);$('#pickup-place-filter').value=place;$('#phone-filter').value=phone;
  navigate('logistics');
}
function showFamilyParcels(phoneId,status){
  if(!state.phones.some(phone=>phone.id===phoneId)||!['pending','in_transit'].includes(status))return;
  if($('#modal').open)closeModal();
  for(const id of ['search','owner-filter','phone-filter','pickup-type-filter','pickup-place-filter','pickup-sort'])$('#'+id).value='';
  selected=status;window.FamilyParcelUI.refreshPickupFilters(false);$('#phone-filter').value=phoneId;
  navigate('logistics');renderParcels();
}
function accountPhoneTitle(account){
  const phone=state.phones.find(phone=>phone.id===account.phone_id),number=window.FamilyParcelLogic.canonicalPhone(phone?.phone||account.phone);
  return [phone?.owner||account.owner||account.label,number||window.FamilyParcelLogic.canonicalPhone(account.phone_full)].filter(Boolean).join(' · ');
}
function healthText(a){const labels={not_connected:'等待授权',connected:'已授权，等待查询',ready:'联网查询正常',partial:'部分结果待核对',syncing:'正在联网查询',auth_expired:'登录已失效',verification_required:'需要平台验证',network_error:'网络连接失败',upstream_error:'平台返回异常',rate_limited:'平台限制了查询频率',unavailable:'此来源暂不可用',auth:'登录已失效',verification:'需要平台验证',network:'网络连接失败',schema:'平台响应需要核对',rate_limit:'平台限制了查询频率',upstream:'平台返回异常',incomplete:'查询结果不完整'};return labels[a.status]||'需要核对';}
function renderAccounts(){window.FamilyParcelUI?.renderUnassignedAccounts();}
function renderPhones(){window.FamilyParcelUI?.renderPhones();}
function navigate(view){
  if(view==='accounts')view='family';
  const diagnostics=view==='activity';if(diagnostics)view='settings';
  const titles={parcels:['取件','码在手边，顺路拿齐。'],logistics:['物流','在途、已签收与历史记录。'],family:['家人与账号','按号码整理，登录与查询分别管理。'],settings:['我的设置','服务连接、更新与同步诊断。']};
  if(!titles[view])return;currentView=view;
  document.querySelectorAll('.view').forEach(v=>v.classList.toggle('hidden',v.id!==view+'-view'));
  document.querySelectorAll('[data-nav]').forEach(b=>{const active=b.dataset.nav===view;b.classList.toggle('active',active);if(active)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current');});
  $('#page-title').textContent=titles[view][0];$('#page-subtitle').textContent=titles[view][1];
  const application=$('#application');if(application)application.dataset.view=view;
  if(view==='parcels')renderPickup();if(view==='logistics')renderParcels();
  if(view==='settings'){loadSettings();loadActivity();if(diagnostics)$('#sync-diagnostics').open=true;}
  window.scrollTo({top:0});$('#page-title').focus?.({preventScroll:true});
}
async function loadActivity(){try{const rows=await api('/api/activity');$('#activity-list').innerHTML=rows.length?rows.map(r=>`<div class="activity-item"><time>${escapeHtml(timeText(r.at))}</time><strong>${escapeHtml(r.label||'系统')}</strong>${escapeHtml(r.message)}</div>`).join(''):'<div class="activity-item">完成账号授权后，会在这里记录查询结果。</div>';}catch(e){toast(e.message);}}
async function loadSettings(){window.FamilyParcelUI?.loadAndroidRelease();try{
  const s=await api('/api/settings');$('#household-code').value=s.access_code;$('#public-url').value=s.public_url||'';
  $('#public-access-card').classList.toggle('hidden',!s.public_url);$('#mobile-view-url').value=s.mobile_view_url||'';$('#mobile-view-card').classList.toggle('hidden',!s.mobile_view_url);
  $('#mobile-view-status').textContent=s.mobile_report_error?'清单生成异常，旧图片可能已过时；请查看管理页面。':s.mobile_report?.generated_at?`最近生成：${timeText(s.mobile_report.generated_at)}。平台最后成功查询时间见图片。`:s.mobile_report_enabled?'正在生成首张清单，请稍后刷新。':'尚未启用自动生成。';
  window.FamilyParcelUI.renderServiceInfo(s);window.FamilyParcelUI?.settings(s);
}catch(e){toast(e.message);}}
function modal(title,content,options={}){
  clearTimeout(qrTimer);if(modalCleanup){const clean=modalCleanup;modalCleanup=null;clean();}
  $('#modal').classList.toggle('detail-modal',!!options.wide);if(window.FamilyParcelUI)window.FamilyParcelUI.setModalTitle($('#modal-title'),title);else $('#modal-title').textContent=title;$('#modal-content').innerHTML=content;$('#modal-content').scrollTop=0;$('#modal').scrollTop=0;window.FamilyParcelUI?.refreshPhoneVisibility();
  if(!$('#modal').open)$('#modal').showModal();
}
function closeModal(){
  clearTimeout(qrTimer);if(modalCleanup){const clean=modalCleanup;modalCleanup=null;clean();}
  $('#modal-content').querySelectorAll('input[autocomplete="one-time-code"],#session-content').forEach(input=>{input.value='';});$('#modal').close();
}
function addAccount(){modal('添加平台账号',`<form id="account-form"><label>平台<select name="provider">${state.providers.map(p=>`<option value="${p}">${names[p]||p}</option>`).join('')}</select></label><label>账号名称<input name="label" placeholder="例如：我的菜鸟 / 妈妈的丰巢" maxlength="80" required></label><label>所属家人<input name="owner" placeholder="例如：我、妈妈" maxlength="50"></label><label>收件手机号（选填）<input name="phone" inputmode="tel" maxlength="30" placeholder="便于识别账号归属"></label><p class="hint">添加后再完成平台授权。可以逐个添加全家的账号。</p><button class="primary wide">添加并连接</button><p class="error" id="form-error"></p></form>`);$('#account-form').addEventListener('submit',async e=>{e.preventDefault();const form=Object.fromEntries(new FormData(e.target));try{const a=await api('/api/accounts',form);await load();await connect(a.id);}catch(err){$('#form-error').textContent=err.message;}});}
async function connect(id){const a=state.accounts.find(a=>a.id===id);if(!a)return;if(a.provider==='pdd'||a.provider==='jd'){await window.FamilyParcelUI.browserLogin(a);return;}if(a.provider==='fengchao'){smsLogin(a);return;}await window.FamilyParcelUI.qrLogin(a);}
function smsLogin(a){window.FamilyParcelUI?.smsLogin(a);}
function importSession(id){const a=state.accounts.find(a=>a.id===id);if(!a)return;if(a.provider==='pdd'){window.FamilyParcelUI.browserLogin(a);return;}modal(`导入${names[a.provider]||a.provider}会话 · ${accountPhoneTitle(a)}`,`<form id="import-form"><p class="muted">仅导入你本人或家人已授权的账号会话。内容会加密保存在服务端，不显示在查询记录中。</p><label>${a.provider==='fengchao'?'Authorization 或会话 JSON':'Cookie 文本或会话 JSON'}<textarea id="session-content" autocomplete="off" spellcheck="false" required></textarea></label><button class="primary wide">保存并联网验证</button><p id="import-error" class="error"></p></form>`);$('#import-form').onsubmit=async e=>{e.preventDefault();try{await api(`/api/accounts/${id}/credentials`,{content:$('#session-content').value});$('#session-content').value='';closeModal();toast('会话已保存，正在联网验证');await load();}catch(err){$('#import-error').textContent=err.message;}};}
function addPhone(){modal('添加收件号码','<form id="phone-form"><label>所属家人<input name="owner" required maxlength="50" placeholder="例如：爸爸"></label><label>手机号<input name="phone" required inputmode="tel" pattern="1[0-9]{10}" maxlength="11"></label><label>备注<input name="note" maxlength="200" placeholder="例如：已绑定我的菜鸟亲友"></label><button class="primary wide">保存号码</button><p id="phone-error" class="error"></p></form>');$('#phone-form').onsubmit=async e=>{e.preventDefault();try{await api('/api/phones',Object.fromEntries(new FormData(e.target)));closeModal();await load();toast('号码归属已保存');}catch(err){$('#phone-error').textContent=err.message;}};}
function addManualPickup() {
  const people = state.phones.map(phone =>
    '<option value="' + escapeHtml(phone.id) + '">' + escapeHtml(phone.owner || '未命名家人') + '</option>').join('');
  modal('添加取件码', `<form id="manual-pickup-form">
    <p class="hint">从快递平台复制取件码，保存到全家的待取清单。</p>
    <label>取件码<input name="code" placeholder="例如 1-2-3456" maxlength="40" required autocomplete="off" spellcheck="false"></label>
    <label>取件地点<input name="location" placeholder="例如 妈妈驿站" maxlength="120" required autocomplete="off"></label>
    <label>收件人<select name="phone_id"><option value="">暂不指定</option>${people}</select></label>
    <label>物品名称（选填）<input name="title" maxlength="100" autocomplete="off"></label>
    <p id="manual-pickup-error" class="error" role="status"></p>
    <button type="submit" class="primary wide">保存到待取清单</button>
  </form>`);
  const form = $('#manual-pickup-form');
  form.elements.code.focus();
  form.onsubmit = async event => {
    event.preventDefault();
    const submit = form.querySelector('button[type="submit"]');
    const error = $('#manual-pickup-error');
    if (submit.disabled) return;
    submit.disabled = true;
    submit.textContent = '正在保存…';
    error.textContent = '';
    try {
      const result = await api('/api/manual-pickups', Object.fromEntries(new FormData(form)));
      if (form.isConnected) {
        closeModal();
        $('#pickup-home-place').value = '';
        $('#pickup-home-phone').value = '';
      }
      const refreshed = await load();
      toast(refreshed === false ? '已保存，清单将在下次刷新时显示' :
        result.created ? '已添加到待取清单' : '清单里已有这条取件信息');
    } catch (failure) {
      error.textContent = failure.message;
      submit.disabled = false;
      submit.textContent = '保存到待取清单';
    }
  };
}
$('#manual-pickup-add').addEventListener('click', addManualPickup);
function detail(id){window.FamilyParcelUI?.detail(id);}
document.addEventListener('click',async e=>{const b=e.target.closest('button');if(!b||b.disabled)return;const busy=['sync-account','toggle','collected','undo'].includes(b.dataset.action),original=b.textContent;if(busy){b.disabled=true;b.setAttribute('aria-busy','true');b.textContent='正在提交…';}try{if(b.dataset.nav)navigate(b.dataset.nav);if(b.dataset.filter){selected=b.dataset.filter;renderParcels();}const id=b.dataset.id;switch(b.dataset.action){case'show-pickup-review':showPickupRelated('review');break;case'show-historical':showPickupRelated('historical');break;case'more-logistics':renderParcels.limit=(renderParcels.limit||40)+40;renderParcels();break;case'copy-pickup-code':await window.FamilyParcelUI.copyPickupCode(id,b);break;case'reset-pickup-home':$('#pickup-home-place').value='';$('#pickup-home-phone').value='';renderPickup();break;case'reset-pickup-filters':resetPickupFilters();break;case'family-show-parcels':showFamilyParcels(b.dataset.phoneId,b.dataset.status);break;case'open-accounts':navigate('accounts');break;case'add-account':addAccount();break;case'connect':await connect(id);break;case'import':importSession(id);break;case'sync-account':{const response=await api(`/api/accounts/${id}/sync`,{});if($('#modal').open)closeModal();toast(window.FamilyParcelLogic.syncFeedback(response));await load();break;}case'toggle':{const a=state.accounts.find(a=>a.id===id);await api(`/api/accounts/${id}`,{enabled:!a.enabled},'PATCH');if($('#modal').open)closeModal();await load();toast(a.enabled?'已暂停账号，授权继续保留':'账号已启用');break;}case'detail':detail(id);break;case'collected':case'undo':await api(`/api/parcels/${id}`,{collected:b.dataset.action==='collected'},'PATCH');if($('#modal').open)closeModal();await load();toast(b.dataset.action==='collected'?'已标记取走':'已撤销手工标记');break;}}catch(err){toast(err.message);}finally{if(busy){b.disabled=false;b.removeAttribute('aria-busy');b.textContent=original;}}});
$('#login-form').onsubmit=async e=>{e.preventDefault();try{await api('/api/session',{code:$('#access-code').value});$('#access-code').value='';$('#login-error').textContent='';await boot();}catch(err){$('#login-error').textContent=err.message;}};
$('#refresh').onclick=()=>window.FamilyParcelUI.requestRefresh();
$('#add-account').onclick=addAccount;$('#add-phone').onclick=addPhone;$('#close-modal').onclick=closeModal;$('#modal').addEventListener('cancel',()=>clearTimeout(qrTimer));$('#modal').addEventListener('close',()=>{if($('#modal').open)return;if(modalCleanup){const clean=modalCleanup;modalCleanup=null;clean();}});$('#search').oninput=renderParcels;$('#owner-filter').onchange=renderParcels;
for(const id of ['phone-filter','pickup-place-filter','pickup-sort'])$('#'+id).onchange=renderParcels;
$('#pickup-type-filter').onchange=()=>{$('#pickup-place-filter').value='';renderParcels();};$('#reset-pickup-filters').onclick=resetPickupFilters;
for(const id of ['pickup-home-place','pickup-home-phone'])$('#'+id).onchange=()=>{renderPickup();window.FamilyParcelUI.refreshPhoneVisibility();};
$('#show-code').onclick=()=>{$('#household-code').type=$('#household-code').type==='password'?'text':'password';$('#show-code').textContent=$('#household-code').type==='password'?'显示':'隐藏';};
$('#copy-code').onclick=async()=>{try{await navigator.clipboard.writeText($('#household-code').value);toast('家庭访问码已复制');}catch{$('#household-code').type='text';$('#household-code').select();toast('请手动复制访问码');}};
$('#copy-public-url').onclick=async()=>{try{await navigator.clipboard.writeText($('#public-url').value);toast('外网地址已复制');}catch{$('#public-url').select();toast('请手动复制外网地址');}};
$('#copy-mobile-view-url').onclick=async()=>{try{await navigator.clipboard.writeText($('#mobile-view-url').value);toast('飞牛清单地址已复制');}catch{$('#mobile-view-url').select();toast('请手动复制清单地址');}};
$('#logout').onclick=async()=>{await api('/api/session',undefined,'DELETE');if(window.FamilyParcelUI?.isTrustedLan()){toast('已清除当前浏览器会话；家中网络仍可免登录。');await load();}else showLogin();};
$('#today').textContent=new Date().toLocaleDateString('zh-CN',{year:'numeric',month:'long',day:'numeric',weekday:'long'});
setInterval(pollDashboardInBackground,5000);
document.addEventListener('visibilitychange',pollDashboardInBackground);
// Both deferred scripts must be ready before the first parcel render uses the
// shared timestamp formatter, even when the local API responds immediately.
document.addEventListener('DOMContentLoaded',boot,{once:true});
