(function(root){
  'use strict';

  function canonicalPhone(value){
    const text=String(value??'').trim().replace(/^\+86(?=1[0-9]{10}$)/,'');
    return /^1[0-9]{10}$/.test(text)?text:'';
  }
  const phoneVisibilityKey='family-parcel-phone-visible';
  function readPhoneVisibility(storage){try{return storage?.getItem(phoneVisibilityKey)!=='false';}catch{return true;}}
  function phoneDescriptor(value,context=''){
    const record=value&&typeof value==='object'?value:{phone:String(value??''),phone_full:canonicalPhone(value),phone_display_kind:context||'recipient'};
    const kind=['recipient','account','platform','ambiguous'].includes(record.phone_display_kind)?record.phone_display_kind:context||'platform';
    const raw=typeof record.phone==='string'?record.phone.trim():'';
    const full=['recipient','account'].includes(kind)?canonicalPhone(record.phone_full):'';
    const masked=canonicalPhone(raw)?canonicalPhone(raw).replace(/^(\d{3})\d{4}(\d{4})$/,'$1****$2'):raw||full.replace(/^(\d{3})\d{4}(\d{4})$/,'$1****$2');
    const hint=kind==='account'?'账号号码，仅用于辨认账号，不代表实际收件人':kind==='ambiguous'?'收件号码存在多个可能，暂不展示完整号码':full?'完整号码来自已授权家庭资料':'平台仅提供脱敏号码';
    return {full,masked,kind,hint};
  }
  function phoneDisplay(value,visible=true,context=''){
    const data=phoneDescriptor(value,context),number=visible&&data.full?data.full:data.masked;
    return (data.kind==='account'&&number?'账号 ':'')+(number||'号码未提供');
  }
  function enabled(connection){return connection?.enabled===true||connection?.enabled===1;}
  function activeAccounts(accounts){return (Array.isArray(accounts)?accounts:[]).filter(enabled);}
  function pausedAccounts(accounts){return (Array.isArray(accounts)?accounts:[]).filter(account=>account&&!enabled(account));}
  function authorized(connection){
    return (connection?.has_credentials===true||connection?.has_credentials===1)&&!['not_connected','auth','auth_expired','verification','verification_required'].includes(connection?.status)&&!['expired','verification','unconnected'].includes(connection?.login_state?.kind);
  }
  function ready(connection){return enabled(connection)&&authorized(connection)&&connection?.status==='ready';}
  function needsReauthorization(connection){return ['auth','auth_expired','verification','verification_required'].includes(connection?.status)||['expired','verification'].includes(connection?.login_state?.kind);}
  function queryHealth(account){
    const kinds=['ready','partial','auth','verification','rate_limit','network','upstream','invalid_response','waiting','syncing','paused','unconnected','unknown'],tones=['success','info','warning','danger','muted'];
    const supplied=account?.query_health;
    if(supplied&&typeof supplied==='object'&&!Array.isArray(supplied)&&kinds.includes(supplied.kind)&&tones.includes(supplied.tone)&&['label','reason','action'].every(key=>typeof supplied[key]==='string'&&supplied[key].trim()))return {kind:supplied.kind,label:supplied.label.trim().slice(0,100),tone:supplied.tone,reason:supplied.reason.trim().slice(0,2000),action:supplied.action.trim().slice(0,1000)};
    const aliases={ready:'ready',partial:'partial',incomplete:'partial',pagination:'partial',auth:'auth',auth_expired:'auth',verification:'verification',verification_required:'verification',rate_limit:'rate_limit',rate_limited:'rate_limit',network:'network',network_error:'network',upstream:'upstream',upstream_error:'upstream',schema:'invalid_response',protocol:'invalid_response',connected:'waiting',syncing:'syncing',not_connected:'unconnected'};
    const kind=!account?'unconnected':!enabled(account)?'paused':aliases[account.status]||(!account.has_credentials?'unconnected':'unknown');
    const labels={ready:'查询正常',partial:'部分记录',auth:'需重新登录',verification:'需要验证',rate_limit:'请求受限',network:'网络失败',upstream:'查询失败',invalid_response:'解析失败',waiting:'等待查询',syncing:'正在查询',paused:'已暂停',unconnected:'未连接',unknown:'状态未知'};
    const action=kind==='auth'?'重新登录此账号。':kind==='verification'?'在官方登录画面完成本人验证。':kind==='partial'?'保留当前登录，稍后再查；已取得的包裹继续显示。':kind==='paused'?'需要时启用账号。':kind==='unconnected'?'点击平台完成授权。':['ready','waiting','syncing'].includes(kind)?'无需重新登录。':'稍后重试，已有包裹与登录继续保留。';
    return {kind,label:labels[kind],tone:kind==='ready'?'success':['waiting','syncing'].includes(kind)?'info':['paused','unconnected'].includes(kind)?'muted':['auth','verification','upstream','invalid_response'].includes(kind)?'danger':'warning',reason:typeof account?.message==='string'&&account.message.trim()?account.message.trim().slice(0,2000):labels[kind],action};
  }
  function scopedPickupSourceReady(source,account){
    if(!source||!account||!enabled(account)||!authorized(account)||loginState(account).kind!=='authenticated'||account.provider!=='pdd'||source.provider!=='pdd'||!['ready','success','partial','incomplete','pagination'].includes(account.status)||!['ready','partial'].includes(queryHealth(account).kind))return false;
    if(!Number.isSafeInteger(account.source_scope_revision)||account.source_scope_revision<=0||source.source_scope!=='assistant_pickup'||!enabled({enabled:source.source_scope_enabled})||source.source_scope_status!=='ready'||source.absent!==false)return false;
    const stamp=source.last_success;
    if(typeof stamp!=='string'||!/^20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?(?:Z|[+-][0-9]{2}:[0-9]{2})$/.test(stamp)||!Number.isFinite(Date.parse(stamp)))return false;
    const scopes=(Array.isArray(account.source_scopes)?account.source_scopes:[]).filter(scope=>scope?.source_scope==='assistant_pickup');
    return scopes.length===1&&enabled(scopes[0])&&scopes[0].status==='ready'&&scopes[0].last_success===stamp&&scopes[0].last_attempt===stamp;
  }
  function scopedMetadata(source,account){return !!source&&!!account&&account.provider==='pdd'&&source.provider==='pdd'&&Number.isSafeInteger(account.source_scope_revision)&&account.source_scope_revision>0&&['','assistant_receive','assistant_pickup'].includes(source.source_scope)&&[true,false,0,1].includes(source.source_scope_enabled)&&typeof source.source_scope_status==='string';}
  function scopedSourcePaused(source,account){
    if(!scopedMetadata(source,account)||!enabled(account)||!authorized(account)||loginState(account).kind!=='authenticated'||!['ready','success','partial','incomplete','pagination'].includes(account.status)||!['ready','partial'].includes(queryHealth(account).kind)||![false,0].includes(source.source_scope_enabled)||source.source_scope_status!=='paused')return false;
    const scopes=(Array.isArray(account.source_scopes)?account.source_scopes:[]).filter(scope=>scope?.source_scope===source.source_scope);
    return scopes.length===1&&[false,0].includes(scopes[0].enabled);
  }
  function retiredSourcePaused(source,account){return !!source&&!!account&&[false,0].includes(account.enabled)&&source.query_suspended===true&&source.health==='paused'&&['cainiao','fengchao','jd','pdd'].includes(source.provider)&&source.provider===account.provider;}
  function sourceQueryHealth(source,account){
    const parent=queryHealth(account);
    if(retiredSourcePaused(source,account))return {kind:'paused',label:'来源已停用',tone:'muted',reason:'此账号来源已停用，保留上次记录供核对。',action:'原始来源和历史仍可查看。'};
    if(scopedMetadata(source,account)){
      const login=loginState(account),raw=queryHealth({...account,query_health:null});
      if(login.kind==='expired')return {kind:'auth',label:'需重新登录',tone:'danger',reason:'平台账号授权已失效，保留上次信息。',action:'在对应账号完成官方登录。'};
      if(login.kind==='verification')return {kind:'verification',label:'需要验证',tone:'danger',reason:'平台要求本人完成安全验证，保留上次信息。',action:'在对应账号完成官方验证。'};
      if(['auth','verification','rate_limit','network','upstream','invalid_response'].includes(raw.kind))return raw;
      if(!['ready','partial'].includes(parent.kind))return parent;
    }
    if(scopedSourcePaused(source,account))return {kind:'paused',label:'范围已停用',tone:'muted',reason:'此查询范围已停用，保留上次记录供核对。',action:'原始来源和历史仍可查看。'};
    return scopedPickupSourceReady(source,account)?{kind:'ready',label:'取件查询正常',tone:'success',reason:'当前待取范围查询成功；收件范围独立更新。',action:'无需重新登录。'}:parent;
  }
  function assistantReceiveCoverage(account){
    if(account?.provider!=='pdd'||!enabled(account)||!Number.isSafeInteger(account.source_scope_revision)||account.source_scope_revision<=0)return 'unknown';
    const rows=(Array.isArray(account.source_scopes)?account.source_scopes:[]).filter(scope=>scope?.source_scope==='assistant_receive');
    if(rows.length!==1||!enabled(rows[0])||rows[0].status!=='partial'||!rows[0].last_success||rows[0].last_success!==rows[0].last_attempt||typeof rows[0].message!=='string')return 'unknown';
    const match=/^收件清单本轮([0-9]{1,3})条（(首屏|分页观察)，非全量）。(?:$|；)/.exec(rows[0].message);
    return match&&Number(match[1])<=300?(match[2]==='首屏'?'first_page':'limited'):'unknown';
  }
  function queryCoverageText(accounts){
    const assistants=(Array.isArray(accounts)?accounts:[]).filter(account=>enabled(account)&&account.provider==='pdd'&&Number.isSafeInteger(account.source_scope_revision)&&account.source_scope_revision>0&&['assistant_receive','assistant_pickup'].every(name=>(Array.isArray(account.source_scopes)?account.source_scopes:[]).some(scope=>scope?.source_scope===name&&enabled(scope))));
    const coverage=assistants.map(assistantReceiveCoverage),note=coverage.length&&coverage.every(kind=>kind==='first_page')?'收件最近取得首屏，非全量':coverage.length&&coverage.every(kind=>kind==='limited')?'收件最近取得有限分页，非全量':coverage.includes('limited')?'收件含有限分页观察，覆盖仍未完整':coverage.includes('first_page')?'部分账号收件仅取得首屏，覆盖仍未完整':'收件覆盖以各账号查询结果为准，尚未证明全量';
    return assistants.length?'拼多多已启用物流助手，查询主号及已绑定号码的待取与收件；'+note+'。京东仍查询主号购物订单，独立京东快递 App 的亲友清单尚未接入；停用账号未结束信息按缓存保留。':'京东、拼多多目前查询主号购物订单，亲友收件清单尚未接入；停用账号未结束信息按缓存保留。';
  }
  function queryIssues(accounts){return (Array.isArray(accounts)?accounts:[]).filter(account=>enabled(account)&&!['ready','waiting','syncing','paused','unconnected'].includes(queryHealth(account).kind));}
  function familyQueryFailures(accounts){return (Array.isArray(accounts)?accounts:[]).filter(account=>enabled(account)&&['invalid_response','upstream','network','rate_limit','unknown'].includes(queryHealth(account).kind));}
  function familyQueryLabel(accounts){const failed=familyQueryFailures(accounts);if(failed.length>1)return `${failed.length} 个账号查询异常`;const kind=failed.length?queryHealth(failed[0]).kind:'';const subject=['jd','pdd','pinduoduo'].includes(failed[0]?.provider)?'订单':'包裹';return {invalid_response:subject+'查询失败',upstream:subject+'查询失败',network:'网络连接失败',rate_limit:'查询受限',unknown:'查询状态未确认'}[kind]||'';}
  function accountAttention(snapshot={}){
    const accounts=new Map((Array.isArray(snapshot.accounts)?snapshot.accounts:[]).filter(account=>account&&typeof account.id==='string').map(account=>[account.id,account]));
    const supplied=snapshot.attention,items=[],seen=new Set(),count=value=>Number.isSafeInteger(value)&&value>=0&&value<=100000?value:0,text=(value,limit)=>typeof value==='string'?value.trim().slice(0,limit):'';
    if(supplied&&supplied.schema_version===1&&Array.isArray(supplied.items)){
      for(const item of supplied.items){
        if(!item||!accounts.has(item.account_id)||seen.has(item.account_id)||!['login','verification','query','partial','paused'].includes(item.kind)||!['danger','warning','info'].includes(item.tone)||!['pickup','coverage','none'].includes(item.impact)||!['login','verify','retry','inspect'].includes(item.action)||!text(item.title,120)||!text(item.reason,2000))continue;
        seen.add(item.account_id);const pending=count(item.pending_count);
        items.push({account_id:item.account_id,kind:item.kind,tone:item.tone,title:text(item.title,120),reason:text(item.reason,2000),impact:item.impact,action:item.action,pending_count:pending,in_transit_count:count(item.in_transit_count),covered_count:Math.min(pending,count(item.covered_count)),last_attempt:text(item.last_attempt,80),last_success:text(item.last_success,80)});
      }
    }else{
      for(const account of accounts.values()){
        const login=loginState(account);if(!enabled(account)||!['expired','verification'].includes(login.kind))continue;
        const verification=login.kind==='verification';items.push({account_id:account.id,kind:verification?'verification':'login',tone:'danger',title:verification?'需要本人验证':'登录已失效',reason:verification?'平台已明确要求本人验证，请在此账号的官方画面完成。':'平台已明确要求重新登录，授权后才能继续查询。',impact:'coverage',action:verification?'verify':'login',pending_count:0,in_transit_count:0,covered_count:0,last_attempt:text(account.last_attempt,80),last_success:text(account.last_success,80)});
      }
    }
    return {schema_version:1,items,action_count:items.filter(item=>item.tone!=='info'&&item.action!=='inspect').length,pickup_count:items.filter(item=>item.impact==='pickup').length,coverage_count:items.filter(item=>item.impact==='coverage').length};
  }
  function filterFamilyByConnection(phones,accounts,mode='all',search=''){
    return filterFamilyPhones(phones,search).filter(phone=>{const linked=activeAccounts(accountsForPhone(phone,accounts));return mode==='connected'?linked.some(loggedIn):mode==='attention'?linked.some(account=>['expired','verification','unconfirmed'].includes(loginState(account).kind))||familyQueryFailures(linked).length>0:true;});
  }
  function readPickupLayout(storage){try{const value=storage?.getItem('family-parcel-pickup-layout');return ['single','double','auto'].includes(value)?value:'auto';}catch{return 'auto';}}
  function shortQueryTime(value,now=Date.now()){
    if(typeof value!=='string'||!value.trim())return '暂无';const date=new Date(value),today=new Date(now);if(Number.isNaN(date.getTime()))return '时间未明';
    const clock=date.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false});return date.toDateString()===today.toDateString()?clock:date.toLocaleDateString('zh-CN',{month:'2-digit',day:'2-digit'})+' '+clock;
  }
  function effectivePickupLayout(preference,width,fontSize=16){
    const forced=width<340||fontSize>18;
    return {mode:forced?'single':preference==='single'?'single':preference==='double'||width<=760?'double':'auto',note:forced&&preference!=='single'?(fontSize>18?'文字已放大，使用单列保证完整阅读。':'窄屏使用单列，取件码完整显示。'):''};
  }
  function pickupSourceAssessment(record,accounts){
    const linked=new Map((accounts||[]).map(account=>[account.id,account])),sources=(record?.sources||[]).filter(source=>source&&typeof source==='object');
    const partial=sources.filter(source=>linked.has(source.account_id)&&sourceQueryHealth(source,linked.get(source.account_id)).kind==='partial');
    const paused=sources.filter(source=>scopedSourcePaused(source,linked.get(source.account_id))||retiredSourcePaused(source,linked.get(source.account_id)));
    const clear=currentPickup(record)&&record.tracking_number_complete===true&&record.absent===false&&record.manual_collected===false&&record.manual_override_needs_review===false&&record.pickup_code_needs_review===false&&record.pickup_verification?.kind!=='receipt_uncertain'&&['status_conflict','owner_conflict','carrier_conflict','pickup_code_conflict'].every(flag=>record[flag]===false)&&sources.every(source=>scopedSourcePaused(source,linked.get(source.account_id))||retiredSourcePaused(source,linked.get(source.account_id))||source.absent===false&&linked.has(source.account_id)&&['ready','partial'].includes(sourceQueryHealth(source,linked.get(source.account_id)).kind));
    let authority='';
    if(clear)for(const source of record.pickup_code_sources||[]){const account=linked.get(source.account_id);if(source.status!=='pending'||source.absent!==false||source.eligible!==true||typeof source.pickup_code!=='string'||!source.pickup_code.trim()||source.pickup_code.trim()!==String(record.pickup_code||'').trim()||!account||!enabled(account)||account.has_credentials!==true||loginState(account).kind!=='authenticated')continue;
      if(source.provider==='fengchao'&&source.health==='ready'&&queryHealth(account).kind==='ready')authority='fengchao';
      if(source.provider==='pdd'&&scopedPickupSourceReady(source,account)&&typeof source.source_id==='string'&&source.source_id&&sources.some(part=>part.account_id===source.account_id&&part.source_id===source.source_id&&scopedPickupSourceReady(part,account)))authority='pdd';
    }
    return {trustedPickup:!!authority,authority,partial,paused,receiveCoverage:partial.map(source=>assistantReceiveCoverage(linked.get(source.account_id))),sourceOnly:!!authority&&(partial.length>0||paused.length>0||authority==='pdd'),accountIds:[...new Set(sources.map(source=>source.account_id).filter(id=>linked.has(id)))]};
  }
  function verifiedPickupNote(assessment){if(!assessment?.sourceOnly)return '';const partial=assessment.partial||[],coverage=assessment.receiveCoverage||[],onlyReceive=partial.every(source=>source.source_scope==='assistant_receive'&&enabled({enabled:source.source_scope_enabled})&&source.source_scope_status==='partial');return '当前取件码已核对'+(!partial.length?'':onlyReceive&&coverage.length===partial.length&&coverage.every(kind=>kind==='first_page')?' · 其他收件清单仅首屏':onlyReceive&&coverage.length===partial.length&&coverage.every(kind=>kind==='limited')?' · 其他收件清单有限分页，非全量':' · 其他查询范围未查全');}
  function accountHealthSummary(accounts){
    const active=(Array.isArray(accounts)?accounts:[]).filter(enabled),partial=active.filter(a=>['partial','incomplete','pagination'].includes(a.status)),login=active.filter(a=>needsReauthorization(a)||a.status==='not_connected');
    const other=active.filter(a=>!['ready','syncing','connected','partial','incomplete','pagination','not_connected','auth','auth_expired','verification','verification_required'].includes(a.status));
    const messages=[partial.length?`${partial.length} 个账号部分查询，已保留取得的包裹`:'',login.length?`${login.length} 个账号需要登录或本人验证`:'',other.length?`${other.length} 个账号查询需核对，已有包裹继续保留`:''].filter(Boolean);
    return messages.length?messages.join('；')+'。具体原因见查询记录。':'';
  }
  function syncFeedback(value){
    const response=value&&typeof value==='object'?value:{};
    if(typeof response.message==='string'&&response.message.trim())return response.message.trim().slice(0,1000);
    if(response.cooldown===true||response.status==='cooldown'){
      const seconds=response.retry_after_seconds;
      return Number.isInteger(seconds)&&seconds>0?`请在 ${seconds} 秒后再试，已有包裹继续保留。`:'刷新暂在冷却中，请稍后再试，已有包裹继续保留。';
    }
    if(response.coalesced===true||response.status==='coalesced')return '已有查询任务，继续查看当前进度。';
    if(response.status==='queued'||response.queued===true)return '刷新已排队，等待后台处理。';
    if(response.accepted===true||response.status==='started')return '刷新请求已接受，请查看后台查询进度。';
    return '刷新请求已提交，请以查询进度和账号最后成功时间为准。';
  }
  function queryScheduleText(value={},fallback={}){
    const valid=seconds=>Number.isInteger(seconds)&&seconds>0&&seconds<=86400;
    const intervals=value?.query_intervals&&typeof value.query_intervals==='object'?value.query_intervals:fallback?.query_intervals;
    const labels={cainiao:'菜鸟',fengchao:'丰巢',jd:'京东',pdd:'拼多多'},groups=new Map();
    if(intervals&&typeof intervals==='object'&&!Array.isArray(intervals))for(const [provider,label]of Object.entries(labels)){
      const seconds=intervals[provider];if(!valid(seconds))continue;
      if(!groups.has(seconds))groups.set(seconds,[]);groups.get(seconds).push(label);
    }
    const duration=seconds=>seconds%3600===0?`${seconds/3600} 小时`:seconds%60===0?`${seconds/60} 分钟`:`${seconds} 秒`;
    if(groups.size)return '后台最早计划：'+[...groups].map(([seconds,providers])=>`${providers.join(' / ')}约 ${duration(seconds)}`).join('，');
    const legacy=valid(value?.interval)?value.interval:fallback?.interval;
    return valid(legacy)?`后台最早计划约 ${duration(legacy)}`:'查询节奏由后台安排';
  }
  function refreshProgress(value){
    const refresh=value&&typeof value==='object'?value:{},active=['queued','running'].includes(refresh.state);
    const labels={queued:'联网刷新已排队',running:'联网刷新进行中',completed:'本轮查询已结束',failed:'本轮查询未完成，已有结果继续保留'};
    if(!Object.hasOwn(labels,refresh.state))return {active:false,text:''};
    const parts=[typeof refresh.message==='string'&&refresh.message.trim()?refresh.message.trim().slice(0,500):labels[refresh.state]];
    const total=refresh.total,completed=refresh.completed;
    if(Number.isInteger(total)&&total>0&&Number.isInteger(completed)&&completed>=0&&completed<=total&&!new RegExp(`已处理\\s*${completed}\\s*/\\s*${total}\\s*个账号`).test(parts[0]))parts.push(`已处理 ${completed} / ${total} 个账号`);
    for(const [key,label]of [['failed','未成功'],['skipped','暂缓']])if(Number.isInteger(refresh[key])&&refresh[key]>0)parts.push(`${refresh[key]} 个${label}`);
    return {active,text:parts.join(' · ')};
  }
  // Compare only stable business facts. Query timestamps, source ordering and
  // generated_at are deliberately absent; a successful poll is not a new event.
  function parcelBusinessIndex(records){
    const result=new Map();
    for(const record of Array.isArray(records)?records:[]){
      if(!record||typeof record.id!=='string'||!record.id||record.record_kind==='order')continue;
      const events=timelineEntries(record.events).map(event=>[String(event.time??''),String(event.text??''),String(event.stage??'')].join('\u001f')).sort();
      result.set(record.id,{ready:currentPickup(record),complete:record.status==='collected'&&record.manual_collected!==true,manual:record.manual_collected===true,
        fingerprint:JSON.stringify([record.status,record.pickup_code||'',events])});
    }
    return result;
  }
  function refreshBusinessChanges(before,records){
    if(!(before instanceof Map))return null;
    const current=parcelBusinessIndex(records);let added=0,taken=0,changed=0;
    for(const [id,next]of current){const previous=before.get(id);
      if(!next.manual&&!previous?.manual&&next.ready&&(!previous||!previous.ready))added++;
      else if(previous&&!previous.complete&&!previous.manual&&next.complete)taken++;
      else if(previous&&!previous.manual&&!next.manual&&previous.fingerprint!==next.fingerprint)changed++;
    }
    return {added,taken,changed,text:[added?`新增待取 ${added} 件`:'',taken?`平台确认已签收 / 已取 ${taken} 件`:'',changed?`物流变化 ${changed} 件`:''].filter(Boolean).join(' · ')||'本轮返回的包裹信息无变化'};
  }
  const familyProviders=Object.freeze(['cainiao','fengchao','jd','pdd']);
  function availableFamilyProviders(data={}){
    const providers=[...familyProviders,...(Array.isArray(data.providers)?data.providers:[]),...(Array.isArray(data.accounts)?data.accounts:[]).map(account=>account?.provider)];
    return [...new Set(providers.filter(provider=>typeof provider==='string'&&/^[a-z][a-z0-9_-]{0,63}$/.test(provider)))];
  }
  function accountsForPhone(phone,accounts,provider){
    return (Array.isArray(accounts)?accounts:[]).filter(account=>typeof phone?.id==='string'&&phone.id&&account.phone_id===phone.id&&(!provider||account.provider===provider));
  }
  function unassignedAccounts(phones,accounts){
    const ids=new Set((phones||[]).map(phone=>phone.id));return (accounts||[]).filter(account=>!account.phone_id||!ids.has(account.phone_id));
  }
  function filterFamilyPhones(phones,search=''){
    const query=String(search||'').trim().toLowerCase(),number=query.replace(/^\+86/,'').replace(/\s/g,'');
    return (phones||[]).filter(phone=>!query||String(phone.owner||'').toLowerCase().includes(query)||String(phone.phone||'').includes(number));
  }
  function loginState(account){
    const states={unconnected:{kind:'unconnected',label:'未登录',tone:'idle'},authenticated:{kind:'authenticated',label:'已登录',tone:'connected'},expired:{kind:'expired',label:'登录失效',tone:'warning'},verification:{kind:'verification',label:'需要验证',tone:'warning'},unconfirmed:{kind:'unconfirmed',label:'异常',tone:'review'}};
    if(!account||account.has_credentials===false||account.has_credentials===0)return states.unconnected;
    if(!(account.has_credentials===true||account.has_credentials===1))return states.unconfirmed;
    if(['auth','auth_expired','auth_required','expired','authentication'].includes(account.status))return states.expired;
    if(['verification','verification_required'].includes(account.status))return states.verification;
    const supplied=account.login_state;
    if(supplied&&typeof supplied==='object'&&!Array.isArray(supplied)&&Object.hasOwn(states,supplied.kind))return states[supplied.kind];
    // Old feeds may establish a successful query, but a saved cookie alone
    // cannot establish that its login is still valid.
    return ['ready','success'].includes(account.status)?states.authenticated:states.unconfirmed;
  }
  function loggedIn(account){return loginState(account).kind==='authenticated';}
  function accountState(account){return loginState(account);}
  function connections(phone){
    return (Array.isArray(phone?.connections)?phone.connections:[]).filter(c=>c?.provider==='fengchao'&&typeof c.account_id==='string'&&c.account_id);
  }
  function chooseConnection(phone){
    return [...connections(phone)].sort((a,b)=>Number(authorized(b))-Number(authorized(a))||Number(ready(b))-Number(ready(a))||Number(enabled(b))-Number(enabled(a))||String(a.account_id).localeCompare(String(b.account_id)))[0]||null;
  }
  function familyQueue(phones){
    const seen=new Set(),queue=[];let skipped=0,invalid=0,readyCount=0,pausedCount=0,reauthCount=0;
    for(const phone of phones||[]){
      const number=canonicalPhone(phone?.phone);if(!number){invalid++;continue;}if(seen.has(number))continue;seen.add(number);
      const connection=chooseConnection(phone);
      if(authorized(connection)){skipped++;if(ready(connection))readyCount++;if(!enabled(connection))pausedCount++;}
      else{queue.push({...phone,phone:number});if(needsReauthorization(connection))reauthCount++;}
    }
    return {queue,skipped,invalid,total:seen.size,readyCount,pausedCount,reauthCount};
  }
  function phoneForAccount(phones,accountId){
    return (phones||[]).find(p=>canonicalPhone(p?.phone)&&connections(p).some(c=>c.account_id===accountId))||null;
  }
  function remainingSeconds(until,now=Date.now()){return Math.max(0,Math.ceil((Number(until||0)-now)/1000));}
  function parsePhoneImport(text,existing=[]){
    const entries=[],errors=[],seen=new Map();let duplicates=0;
    const clean=value=>value.replace(/^[\s,，;；|:：]+|[\s,，;；|:：]+$/g,'').trim();
    const lines=String(text??'').split(/\r?\n/);
    const nonempty=lines.filter(line=>line.trim()).length;
    if(!nonempty||nonempty>100)return {entries,rows:[],duplicates,errors:[{row:0,message:'每次请输入 1 至 100 行号码。'}]};
    lines.forEach((raw,index)=>{
      if(!raw.trim())return;
      const line=raw.trim().replace(/\+86[ \t]+(?=1[0-9]{10}(?![0-9]))/g,'+86');
      const matches=[...line.matchAll(/(?:\+86)?1[0-9]{10}/g)].filter(m=>!/[0-9]/.test(line[m.index-1]||'')&&!/[0-9]/.test(line[m.index+m[0].length]||''));
      if(matches.length!==1){errors.push({row:index+1,message:'每行请填写一个完整大陆手机号；不支持尾号、掩码或多个号码。'});return;}
      const match=matches[0],phone=canonicalPhone(match[0]);
      let owner=clean(line.slice(0,match.index)),tail=clean(line.slice(match.index+match[0].length)),note;
      if(owner){if(tail)note=tail;}else if(tail){const fields=tail.split(/[,，;；|\t]+/).map(clean).filter(Boolean);owner=fields.shift()||'';if(fields.length)note=fields.join(' ');}
      owner=owner||`家人${phone.slice(-4)}`;
      if(owner.length>50||note?.length>200){errors.push({row:index+1,message:'称呼最多 50 个字符，备注最多 200 个字符。'});return;}
      const previous=seen.get(phone);
      if(previous){if(previous.owner!==owner||previous.note!==note)errors.push({row:index+1,message:'同一号码出现了不同称呼或备注，请合并后预览。'});else duplicates++;return;}
      const old=(existing||[]).find(p=>canonicalPhone(p.phone)===phone);
      if(old&&old.owner!==owner)errors.push({row:index+1,message:'该号码已有不同归属，请保留原称呼或先核对号码簿。'});
      const entry={line:index+1,phone,owner,...note===undefined?{}:{note}};seen.set(phone,entry);entries.push(entry);
    });
    return {entries,rows:entries.map(({line,...row})=>row),errors,duplicates};
  }
  function timelineEntries(events){
    const entries=(Array.isArray(events)?events:[]).filter(e=>e&&typeof e==='object').map(event=>({
      time:event.time??'',
      text:[event.text,event.description,event.desc,event.context].find(value=>typeof value==='string'&&value.trim())?.trim()||'',
      stage:typeof event.stage==='string'?event.stage.trim():'',stage_origin:event.stage_origin,
      state_scope:['unmatched_lifecycle','courier_collection'].includes(event.state_scope)?event.state_scope:'',
      stages:eventStages(event),
      sources:(Array.isArray(event.sources)?event.sources:[]).filter(s=>s&&typeof s==='object').map(s=>({provider:String(s.provider||''),label:String(s.label||'')})),
    })).filter(e=>e.text);
    // Only reorder when every actual event has a complete, parseable time.
    // Undated and relative source text keeps its upstream order.
    return entries.every(event=>transportTimeMillis(event.time)!==null)?entries.sort((a,b)=>transportTimeMillis(b.time)-transportTimeMillis(a.time)):entries;
  }
  function currentTransportEvent(record){
    const events=timelineEntries(record?.events).filter(event=>event.state_scope!=='unmatched_lifecycle');
    if(record?.status==='collected'&&record.status_conflict===true){
      const time=String(record.collected_at??'').trim(),text=typeof record.status_raw==='string'?record.status_raw.trim():'';
      // A later reused-waybill track stays in the complete history, but does
      // not replace the exact original collection evidence in the summary.
      return time&&text?events.find(event=>String(event.time).trim()===time&&event.text===text)||null:null;
    }
    return events[0]||null;
  }
  function eventStages(event){
    const values=Array.isArray(event?.stages)?event.stages:[];
    const entries=values.length?values:event?.stage?[{stage:event.stage,origin:event.stage_origin}]:[];
    return entries.filter(item=>item&&typeof item.stage==='string'&&item.stage.trim()).map(item=>({
      stage:item.stage.trim().slice(0,80),origin:['source','derived'].includes(item.origin)?item.origin:'unknown',
      provider:typeof item.provider==='string'?item.provider:'',label:typeof item.label==='string'?item.label:'',
    }));
  }
  function timestampText(value,missing='平台未提供'){
    if(value===undefined||value===null||String(value).trim()==='')return missing;
    const raw=String(value).trim();let instant=null;
    // Unix time has an explicit UTC meaning. Only accept the documented digit
    // lengths and a bounded calendar range; unrelated numeric text stays raw.
    if(/^\d{10}$|^\d{13}$/.test(raw)){
      const millis=Number(raw)*(raw.length===10?1000:1);
      if(millis>=Date.UTC(2000,0,1)&&millis<Date.UTC(2101,0,1))instant=new Date(millis);
    }else if(/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw)){
      const parsed=new Date(raw);if(!Number.isNaN(parsed.getTime()))instant=parsed;
    }
    if(!instant)return `${raw}（来源原文）`;
    const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).formatToParts(instant);
    const part=type=>parts.find(item=>item.type===type).value;
    return `${part('year')}-${part('month')}-${part('day')} ${part('hour')}:${part('minute')}:${part('second')}（北京时间）`;
  }
  function transportTimeMillis(value){
    const raw=String(value??'').trim();let millis;
    if(/^\d{10}$|^\d{13}$/.test(raw))millis=Number(raw)*(raw.length===10?1000:1);
    else{
      const match=raw.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$/i);
      if(!match)return null;
      const [,year,month,day,hour,minute,second]=match,calendar=new Date(Date.UTC(+year,+month-1,+day));
      if(calendar.getUTCFullYear()!==+year||calendar.getUTCMonth()!==+month-1||calendar.getUTCDate()!==+day||+hour>23||+minute>59||+(second||0)>59)return null;
      // Unzoned domestic platform trace times are Beijing wall-clock time.
      const normalized=raw.replace(' ','T')+(match[7]?'':'+08:00');millis=Date.parse(normalized);
    }
    return Number.isFinite(millis)&&millis>=Date.UTC(2000,0,1)&&millis<Date.UTC(2101,0,1)?millis:null;
  }
  function completionEvidenceKind(event){
    if(!event||['unmatched_lifecycle','courier_collection'].includes(event.state_scope))return '';
    const text=typeof event.text==='string'?event.text.trim():'';
    if(/(?:订单|交易).{0,16}(?:完成|成功|关闭|取消)|自动确认收货|确认收货|完成支付|付款成功|退款成功/.test(text))return '';
    if(/拒收|退回|丢失|破损|配送异常|运输异常|配送失败|投递失败|派送失败|未成功|(?:未|没有|无法|不能|非|预计|预估|计划|待|等待|准备|即将|将于).{0,18}(?:签收|妥投|取件|领取|取出|取走|送达|配送完成|完成配送|派送成功|投递)|配送(?:尚未|未|没有|无法|不能).{0,6}完成/.test(text))return '';
    if(/尚未|还未|未能|未确认.{0,8}(?:签收|取件|取走|取出|领取)|没有.{0,12}(?:签收|取走|取出|领取|妥投|送达)|未(?:被|完成|曾|本人)?(?:签收|取件|取走|取出|领取|妥投|送达)|签收失败|撤回签收|撤销签收|取消签收/.test(text))return '';
    const recipient=/(?:本人|收件人|客户|您|你)(?:已)?从[^，。；;]{0,24}(?:取走|取出|领取)|(?:本人|收件人|客户)(?:已)?(?:取件|签收)|您的(?:快件|包裹)已(?:取走|取出|领取)/.test(text);
    if(/(?:快递员|配送员|揽收员|派件员)[^，。；;]{0,16}(?:取件|取走|取出|领取)/.test(text)&&!recipient)return '';
    if(/已取走|已领取|已取出|已从[^，。；;]{0,24}取出.{0,8}签收/.test(text)||recipient)return 'recipient_withdrawal';
    const source=eventStages(event).filter(item=>item.origin==='source').map(item=>item.stage);
    if(source.some(stage=>/^(?:待取件|待领取|待自提|等待取件|等待领取|已入柜|暂存)$/.test(stage)))return '';
    if(/等待[^，。；;]{0,6}(?:领取|取件)|待取件|待领取|待自提|待自取|请自提|请自取|请[^，。；;]{0,16}(?:凭|携带)[^，。；;]{0,16}(?:领取|取件)|凭(?:取件)?码[^，。；;]{0,12}(?:领取|取件)|已入柜|入柜成功|暂存|存放|代收(?!点)|代签|代理签收|签收人[^，。；;]{0,12}(?:门卫|保安|前台|代收点)|已由[^，。；;]{0,12}(?:门卫|保安|前台)[^，。；;]{0,8}签收/.test(text))return '';
    if(/(?:已送达|已投递|已送至|已到达)[^，。；;]{0,60}(?:代收点|驿站|自提点|服务站|快递柜|自提柜|柜机|丰巢)/.test(text)&&!/已签收|签收成功|已妥投/.test(text))return '';
    if(/(?:已经?送达|已经?到达|投递至)[^，。；;]{0,60}(?:配送站|分拣|转运|分拨|网点|营业部|配送中心|集散中心|运输中心|处理中心|营业点|营业站|快递营业厅)|(?:已|正|正在)离开|发往|运往|运输中|正在运输|正在转运|派送中|配送中|派件中|继续派送|已揽收|已发货|准备签收/.test(text))return '';
    if(/已签收|签收成功|已经?妥投|妥投成功|已经?送达|配送(?:已)?完成|已经?完成配送|(?:已)?派送成功|已投递|(?:已)?派送至(?:本人|收件人|客户)|已由[^，。；;]{1,30}签收/.test(text))return 'carrier_receipt';
    if(source.some(stage=>/^(?:已取走|已领取|已取出)$/.test(stage)))return 'recipient_withdrawal';
    return source.some(stage=>/^(?:SIGNED|DELIVERED|已签收|快件签收|签收成功|已妥投|妥投|已送达|已配送|配送完成|配送已完成|已完成配送|派送成功|已派送成功|已投递)$/i.test(stage))?'carrier_receipt':'';
  }
  function completionDate(record){
    if(record?.status!=='collected')return null;
    // A manual ledger timestamp records the user's confirmation action, not
    // the actual delivery/pickup day. Never group history by that action time.
    const collected=record.manual_collected?null:transportTimeMillis(record.collected_at);
    if(collected!==null)return {millis:collected,time:record.collected_at,origin:'collected_at'};
    if(record.status_conflict===true)return null;
    const candidates=timelineEntries(record.events).map(event=>({event,kind:completionEvidenceKind(event)}))
      .filter(item=>item.kind&&(record.completion_basis!=='native_pickup'||item.kind==='recipient_withdrawal'));
    if(!candidates.length||candidates.some(item=>transportTimeMillis(item.event.time)===null))return null;
    const latest=candidates.reduce((a,b)=>transportTimeMillis(a.event.time)>=transportTimeMillis(b.event.time)?a:b);
    return {millis:transportTimeMillis(latest.event.time),time:latest.event.time,origin:'transport_event'};
  }
  function completedGroups(records,now=Date.now()){
    const day=value=>new Date(value+8*3600000).toISOString().slice(0,10),today=Number.isFinite(now)?day(now):'',yesterday=Number.isFinite(now)?day(now-86400000):'';
    const groups=new Map();
    (Array.isArray(records)?records:[]).forEach((record,index)=>{
      if(record?.status!=='collected')return;
      const evidence=completionDate(record),key=evidence?day(evidence.millis):'unknown';
      if(!groups.has(key))groups.set(key,[]);groups.get(key).push({record,index,millis:evidence?.millis??null});
    });
    return [...groups].sort(([a],[b])=>a==='unknown'?1:b==='unknown'?-1:b.localeCompare(a)).map(([key,items])=>({
      key,label:key==='unknown'?'日期待确认':key===today?'今天':key===yesterday?'昨天':`${key.slice(0,4)}年${key.slice(5,7)}月${key.slice(8,10)}日`,
      records:items.sort((a,b)=>(b.millis??0)-(a.millis??0)||a.index-b.index).map(item=>item.record),
    }));
  }
  function historicalPending(record,now=Date.now()){
    if(record?.status!=='pending'||currentPickup(record)||pickupAction(record).kind==='records_only')return false;
    const times=timelineEntries(record.events).map(event=>transportTimeMillis(event.time));
    // An undated newer trace may still describe a current pickup. Do not hide
    // that uncertainty behind an older dated trace.
    return !!times.length&&times.every(value=>value!==null)&&Number.isFinite(now)&&now-Math.max(...times)>30*86400000;
  }
  function phoneParcelSummary(phone,records,accounts,now=Date.now()){
    const linked=accountsForPhone(phone,accounts),accountIds=new Set(linked.map(account=>account.id));
    const summary={pending:0,inTransit:0,historicalPending:0,unconfirmedPending:0,conflictedPending:0,receiptUncertainPending:0,unlinkedReceiptUncertain:0,
      hasQueryIssue:linked.some(account=>!enabled(account)||!authorized(account)||!['ready','syncing','connected'].includes(account.status))};
    if(typeof phone?.id!=='string'||!phone.id)return summary;
    // Dashboard records already represent physical parcels merged by the store.
    // Never add source rows, guess from a masked number, or count order-only data.
    const seen=new Set();
    for(const record of Array.isArray(records)?records:[]){
      if(!record||record.record_kind==='order'||record.manual_collected)continue;
      const identity=typeof record.id==='string'&&record.id?record.id:record;
      if(seen.has(identity))continue;seen.add(identity);
      const recipients=recipientPhoneIds(record),matches=recipients.includes(phone.id);
      if(matches){
        if(record.status==='pending'){
          if(currentPickup(record))summary.pending++;
          if(pickupAction(record).kind==='review')summary.hasQueryIssue=true;
          if(recipients.length>1||record.owner_conflict)summary.conflictedPending++;
        }else if(record.status==='in_transit'&&logisticsDisplay(record).kind==='current')summary.inTransit++;
        if(record.needs_review||record.absent||recipients.length>1)summary.hasQueryIssue=true;
      }else if(!recipients.length&&record.status==='pending'){
        const sources=Array.isArray(record.sources)?record.sources:[];
        const linkedPending=sources.length?sources.some(source=>!source?.absent&&source?.status==='pending'&&accountIds.has(source?.account_id)):
          !record.absent&&accountIds.has(record.account_id);
        if(linkedPending&&currentPickup(record))summary.unconfirmedPending++;
      }
    }
    return summary;
  }
  function browserPoint(clientX,clientY,rect,viewport){
    const width=Number(viewport?.width),height=Number(viewport?.height);
    if(!Number.isInteger(width)||!Number.isInteger(height)||width<1||height<1||width>4096||height>4096||!rect||!Number.isFinite(rect.left)||!Number.isFinite(rect.top)||!Number.isFinite(rect.width)||!Number.isFinite(rect.height)||rect.width<=0||rect.height<=0||!Number.isFinite(clientX)||!Number.isFinite(clientY))return null;
    return {x:Math.max(0,Math.min(width-1,Math.floor((clientX-rect.left)*width/rect.width))),y:Math.max(0,Math.min(height-1,Math.floor((clientY-rect.top)*height/rect.height)))};
  }
  const pickupTypes=Object.freeze({store:'门店',station:'驿站',fengchao:'丰巢柜',other:'其他取件点',missing:'地点待补充'});
  function recipientPhoneIds(record){
    // The backend derives these IDs from full recipient numbers before masking.
    // A platform account's login number and matching suffixes are not evidence.
    return [...new Set((Array.isArray(record?.recipient_phone_ids)?record.recipient_phone_ids:[]).filter(id=>typeof id==='string'&&id))];
  }
  function pickupSources(record){return (Array.isArray(record?.pickup_code_sources)?record.pickup_code_sources:[]).filter(s=>s&&typeof s==='object'&&typeof s.pickup_code==='string'&&s.pickup_code.trim());}
  function cleanLocation(value){return typeof value==='string'?value.trim().replace(/\s+/g,' '):'';}
  function locationName(record){return cleanLocation(record?.location_display)||cleanLocation(record?.location);}
  function originalLocations(record){return [...new Set([record?.location,...(Array.isArray(record?.location_original_names)?record.location_original_names:[]),...(Array.isArray(record?.location_aliases)?record.location_aliases:[])].map(cleanLocation).filter(Boolean))];}
  function mappedLocation(record,value){
    const place=cleanLocation(value),display=cleanLocation(record?.location_display);
    // Only the server's approved display aliases map a source location. Raw
    // names retained for evidence/search may belong to a different manual group.
    const approved=[record?.location,...(Array.isArray(record?.location_aliases)?record.location_aliases:[])].map(cleanLocation);
    return place&&display&&(approved.includes(place)||place===display)?display:place;
  }
  function lockerTiming(record,now=Date.now()){
    if(!currentPickup(record)||!Array.isArray(record.sources)||!record.sources.some(s=>s?.provider==='fengchao'&&s.status==='pending'&&s.absent===false))return null;
    const v=record.locker_timing,stamp=value=>{if(typeof value!=='string')return null;const m=/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})$/.exec(value);if(!m||+m[1]<2000||+m[1]>2100||+m[2]<1||+m[2]>12||+m[3]<1||+m[3]>new Date(Date.UTC(+m[1],+m[2],0)).getUTCDate()||+m[4]>23||+m[5]>59||+(m[6]||0)>59)return null;const parsed=Date.parse(value);return Number.isFinite(parsed)?parsed:null;};
    if(!v||typeof v!=='object'||Array.isArray(v)||!['estimated','retained','awaiting_platform','unavailable'].includes(v.kind)||!['stored_at_estimate','reset_observed_estimate','platform_retained','awaiting_platform','stale'].includes(v.basis)||typeof v.stale!=='boolean'||v.reference_hours!==18||typeof v.label!=='string'||v.label.length>80||typeof v.message!=='string'||v.message.length>300)return null;
    for(const key of ['stored_at','deadline_at','reset_observed_at','observed_at'])if(typeof v[key]!=='string'||v[key].length>80||v[key]&&stamp(v[key])===null)return null;
    const stored=stamp(v.stored_at),deadline=stamp(v.deadline_at),reset=stamp(v.reset_observed_at),observed=stamp(v.observed_at),anchor=v.basis==='reset_observed_estimate'?reset:stored;
    if(v.kind==='estimated'&&(v.stale||!['stored_at_estimate','reset_observed_estimate'].includes(v.basis)||v.basis==='stored_at_estimate'&&v.reset_observed_at||stored===null||deadline===null||anchor===null||observed===null||anchor<stored||anchor>observed||deadline-anchor!==18*3600000))return null;
    if(v.kind==='retained'&&v.basis!=='platform_retained'||v.kind==='awaiting_platform'&&v.basis!=='awaiting_platform'||v.kind==='unavailable'&&v.basis!=='stale'||v.kind!=='estimated'&&v.deadline_at)return null;
    const short=value=>{if(value===null)return '';const parts=Object.fromEntries(new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(new Date(value)).map(p=>[p.type,p.value]));return parts.month+'-'+parts.day+' '+parts.hour+':'+parts.minute;},entry=short(stored),prefix=entry?'入柜 '+entry+' · ':'';
    let caption;if(v.stale||v.kind==='unavailable'||anchor!==null&&anchor>now+120000)caption=prefix+'计时待同步';else if(v.kind==='retained')caption=prefix+'平台显示滞留';else if(v.kind!=='estimated')caption=prefix+'平台未标滞留 · 计时待同步';else if(deadline<=now)caption=prefix+'参考时间已到 · 待同步';else {const minutes=Math.ceil((deadline-now)/60000),left=String(Math.floor(minutes/60)).padStart(2,'0')+':'+String(minutes%60).padStart(2,'0');caption=prefix+(v.basis==='reset_observed_estimate'?'重置后约剩 ':'约剩 ')+left;}
    const clearRetained=!v.stale&&v.basis==='reset_observed_estimate'&&reset!==null&&stored!==null&&observed!==null&&reset>=stored&&reset<=observed;
    return {kind:v.kind,caption,detail:caption+(reset===null?'':'\n发现滞留解除 '+short(reset)+'（发现时间，非实际重置时间）')+'\n'+(v.message||'按18小时参考估算，实际状态以丰巢为准。'),clearRetained};
  }
  function pickupAttention(record){
    const clock=lockerTiming(record);if(clock&&!record.locker_timing.stale){if(clock.kind==='retained')return {kind:'retained',provider:'fengchao',label:'丰巢滞留中',status_text:'滞留中'};if(['estimated','awaiting_platform'].includes(clock.kind))return null;}
    if(!currentPickup(record))return null;
    const current=(Array.isArray(record.sources)?record.sources:[]).filter(source=>source&&source.provider==='fengchao'&&!source.absent&&(!source.status||source.status==='pending'));
    const raw=value=>typeof value==='string'&&/^(?:丰巢)?滞留中$/.test(value.trim());
    const attentionSources=(Array.isArray(record.pickup_attention_sources)?record.pickup_attention_sources:[]).filter(source=>source&&source.provider==='fengchao'&&!source.absent&&(!source.status||source.status==='pending'));
    const declared=record.pickup_attention?.kind==='retained'&&(record.pickup_attention.provider==='fengchao'||attentionSources.some(source=>raw(source.status_text)))||attentionSources.some(source=>source.kind==='retained');
    if(!declared&&!current.some(source=>raw(source.status_raw))&&!((record.provider==='fengchao'||current.length>0)&&raw(record.status_raw)))return null;
    return {kind:'retained',provider:'fengchao',label:'丰巢滞留中',status_text:'滞留中'};
  }
  function groupedPickupSources(record){
    const groups=new Map();
    for(const source of pickupSources(record)){
      const code=source.pickup_code.trim(),location=mappedLocation(record,source.location);
      // The server has already merged this physical parcel. Code grouping is
      // local to its evidence drawer; it never merges parcels or their places.
      const key=code;
      if(!groups.has(key))groups.set(key,{code,location,locations:[],sources:[]});
      const group=groups.get(key);if(location&&!group.locations.includes(location))group.locations.push(location);group.sources.push(source);
    }
    return [...groups.values()];
  }
  function pickupPoints(record){
    const locations=new Map(),sources=pickupSources(record);
    const primary=locationName(record);if(primary)locations.set(primary,false);
    for(const source of sources){
      const place=mappedLocation(record,source.location);
      if(place&&!source.absent&&(source.eligible===true||source.fallback_eligible===true)&&record?.status!=='collected')locations.set(place,locations.get(place)||source.provider==='fengchao');
    }
    return [...locations].map(([place,fengchao])=>({place,type:/丰巢/.test(place)||fengchao?'fengchao':/驿站/.test(place)?'station':/门店|便利店|超市|商店|店铺|服务店|自提店|代收店/.test(place)?'store':'other'}));
  }
  function matchesPickupFilters(record,filters={}){
    const ids=recipientPhoneIds(record),points=pickupPoints(record);
    if(filters.phoneId&&(filters.phoneId==='__unlinked__'?ids.length:!ids.includes(filters.phoneId)))return false;
    // Match type and place on the same evidence item, rather than combining
    // unrelated locations from two sources of the merged physical parcel.
    if(!filters.type&&!filters.place)return true;
    return points.length?points.some(point=>(!filters.type||point.type===filters.type)&&(!filters.place||point.place===filters.place)):(!filters.type||filters.type==='missing')&&(!filters.place||filters.place==='__missing__');
  }
  function pickupCodeCompare(a,b){
    const code=value=>displayPickupCode(value)&&typeof value.pickup_code==='string'?value.pickup_code.trim():'';
    const left=code(a),right=code(b);if(!left||!right)return Number(!left)-Number(!right)||String(a?.id||'').localeCompare(String(b?.id||''));
    const x=left.match(/\d+|\D+/g)||[],y=right.match(/\d+|\D+/g)||[];
    for(let i=0;i<Math.min(x.length,y.length);i++){
      let difference=0;
      if(/^\d+$/.test(x[i])&&/^\d+$/.test(y[i])){
        const n=x[i].replace(/^0+(?=\d)/,''),m=y[i].replace(/^0+(?=\d)/,'');difference=n.length-m.length||(n<m?-1:n>m?1:0);
      }else difference=x[i].localeCompare(y[i],'zh-CN');
      if(difference)return difference;
    }
    return x.length-y.length||String(a?.id||'').localeCompare(String(b?.id||''));
  }
  function logisticsDisplay(record){
    if(record?.status!=='in_transit')return {kind:'none',label:'',reason:''};
    const value=record.logistics_display;
    if(value&&typeof value==='object'&&!Array.isArray(value)&&['current','history','order'].includes(value.kind)&&typeof value.label==='string'&&value.label.trim()&&value.label.length<=80&&typeof value.reason==='string'&&value.reason.length<=240)return value;
    return record.query_suspended===true?{kind:'history',label:'历史与停查',reason:'来源已停查，保留上次物流。'}:{kind:'current',label:'正在跟进',reason:''};
  }
  function orderDisplayRows(orders,parcels){
    const result=[],seen=new Set();for(const row of [...(Array.isArray(orders)?orders:[]),...(Array.isArray(parcels)?parcels:[]).filter(p=>logisticsDisplay(p).kind==='order')]){
      if(!row||typeof row.id!=='string'||!row.id||seen.has(row.id))continue;seen.add(row.id);result.push(row);
    }return result;
  }
  function filterParcels(records,filters={}){
    const search=String(filters.search||'').trim().toLowerCase();
    const stateMatches=p=>!filters.status||filters.status==='all'||filters.status==='review'&&(pickupAction(p).kind==='review'||['unknown','exception'].includes(p.status))||filters.status==='pending'&&currentPickup(p)||filters.status==='in_transit'&&logisticsDisplay(p).kind==='current'||filters.status==='transit_history'&&logisticsDisplay(p).kind==='history'||!['pending','review','in_transit','transit_history'].includes(filters.status)&&p.status===filters.status;
    const result=(Array.isArray(records)?records:[]).filter(p=>stateMatches(p)&&(!filters.owner||p.owner===filters.owner)&&matchesPickupFilters(p,filters)&&(!search||[p.tracking_number,p.owner,p.location,p.title,p.pickup_code,...originalLocations(p),...pickupPoints(p).map(point=>point.place)].join(' ').toLowerCase().includes(search)));
    return filters.sort==='code'?[...result].sort(pickupCodeCompare):result;
  }
  function pickupWarning(record){
    if(record?.status==='collected'||pickupAction(record).kind==='records_only')return '';
    if(record?.query_suspended===true)return record?.pickup_code_conflict?'来源已停用；取件码有冲突，请到详情核对。':'来源已停用 · 上次取件信息，领取前请核对。';
    if(record?.pickup_code_conflict)return record.pickup_code_conflict_message||'多个来源取件码不一致，请点详情核对。';
    return record?.pickup_code_needs_review?(record.pickup_code_message||'显示最后有效待取码，来源账号查询异常，请核对。'):'';
  }
  function usablePickupCode(value){return typeof value==='string'&&!['','needsms','need_sms','null','none','unknown','undefined','--','暂无','无','待获取','0','-1','true','false'].includes(value.trim().toLowerCase());}
  function pickupAction(record){
    const none={kind:'none',label:'无需取件',reason:''};
    if(!record||record.record_kind==='order')return none;
    const hasCode=usablePickupCode(record.pickup_code),risk=['status_conflict','pickup_code_conflict','owner_conflict','carrier_conflict','manual_override_needs_review'].some(key=>record[key]===true);
    const review=reason=>({kind:'review',label:'状态待核对',reason:reason||'旧记录尚未包含明确的当前待取信息。'});
    const value=record.pickup_action,valid=value&&typeof value==='object'&&!Array.isArray(value)&&['ready','code_missing','review','records_only','none'].includes(value.kind)&&typeof value.label==='string'&&value.label.length<=80&&typeof value.reason==='string'&&value.reason.length<=600;
    if(valid&&value.kind==='review')return {kind:value.kind,label:value.label,reason:value.reason};
    if(record.manual_collected||record.status!=='pending')return none;
    if(record.absent){if(valid&&value.kind==='records_only')return risk?review('不同来源的状态或取件信息存在分歧，请查看来源。'):{kind:value.kind,label:value.label,reason:value.reason};return none;}
    if(risk)return review('不同来源的状态或取件信息存在分歧，请查看来源。');
    if(record.query_suspended===true&&!(valid&&value.kind==='records_only'))return review('来源已停用，已保留上次记录；启用后可查询当前状态。');
    if(value!==undefined&&value!==null&&!valid)return review('清单的取件状态格式无法确认，请联网更新后核对。');
    if(valid){
      if(value.kind==='ready'&&hasCode||value.kind==='code_missing'&&!hasCode||value.kind==='review'||value.kind==='records_only')return {kind:value.kind,label:value.label,reason:value.reason};
      return review('清单的取件状态与取件码不一致，请联网更新后核对。');
    }
    if(!hasCode&&pickupVerification(record))return {kind:'records_only',label:'收件记录',reason:'上次记录只包含代收或投递信息，未确认当前待取。'};
    return review(hasCode?'已保留上次取件码，请联网更新后核对当前状态。':'旧记录尚未包含明确的当前待取信息。');
  }
  function currentPickup(record){return ['ready','code_missing'].includes(pickupAction(record).kind);}
  function pickupRecord(record){const kind=pickupAction(record).kind;return record?.status==='pending'&&!record.manual_collected&&(kind==='records_only'||record.absent===true&&kind!=='review');}
  function pickupVerification(record){
    if(!record||record.record_kind==='order'||record.status!=='pending'||record.manual_collected||record.absent)return null;
    const value=record.pickup_verification;
    if(!value||typeof value!=='object'||Array.isArray(value)||value.kind!=='receipt_uncertain'||typeof value.label!=='string'||!value.label.trim()||typeof value.message!=='string'||!value.message.trim())return null;
    const eventTime=typeof value.event_time==='string'?value.event_time.trim():typeof value.event_time==='number'&&Number.isFinite(value.event_time)?value.event_time:'';
    return {label:value.label.trim().slice(0,120),message:value.message.trim().slice(0,1200),event_time:eventTime};
  }
  function displayPickupCode(record){return usablePickupCode(record?.pickup_code)&&record.status!=='collected'&&!record.manual_collected&&!record.absent&&(record.status==='pending'||pickupSources(record).some(s=>!s.absent&&s.status!=='collected'&&(s.eligible===true||s.fallback_eligible===true)));}
  function uncertainPickup(record){return pickupAction(record).kind==='records_only';}
  function pickupHomeModel(records,filters={},now){
    const seen=new Set(),parcels=(Array.isArray(records)?records:[]).filter((record,index)=>{
      if(!record||record.record_kind==='order')return false;
      const key=record.id||index;if(seen.has(key))return false;seen.add(key);return true;
    });
    // An absent source row is retained history, not a current pickup. The NAS
    // aggregate stays present when another source still returns this parcel.
    const pending=parcels.filter(record=>record.status==='pending'&&!record.manual_collected),current=parcels.filter(currentPickup),historical=pending.filter(record=>pickupRecord(record)),review=parcels.filter(record=>pickupAction(record).kind==='review'||['unknown','exception'].includes(record.status));
    const visible=filterParcels(current,filters),withCode=visible.filter(record=>pickupAction(record).kind==='ready'),missingCode=visible.filter(record=>pickupAction(record).kind==='code_missing'),unconfirmed=filterParcels(pending.filter(uncertainPickup),filters);
    return {current,visible,withCode,missingCode,review:filterParcels(review,filters),unconfirmed,historical,confirmedCount:visible.length,totalConfirmed:current.length};
  }
  function readPickupPresentation(storage){
    const result={mode:'cards',sort:'platform'};
    try{const mode=storage?.getItem('family-parcel-pickup-view'),sort=storage?.getItem('family-parcel-pickup-order');if(['cards','compact'].includes(mode))result.mode=mode;if(['platform','phone','code','urgency'].includes(sort))result.sort=sort;}catch{}
    return result;
  }
  function pickupRecipientGroup(record,phones=[]){
    const ids=recipientPhoneIds(record),rows=Array.isArray(phones)?phones:[],index=ids.length===1?rows.findIndex(phone=>phone.id===ids[0]):-1;
    if(ids.length>1||record?.owner_conflict===true)return {key:'ambiguous',kind:'ambiguous',rank:rows.length,phone:null};
    if(index>=0)return {key:'phone:'+ids[0],kind:'recipient',rank:index,phone:rows[index]};
    return {key:'unknown',kind:'unknown',rank:rows.length+1,phone:null};
  }
  function pickupDisplayOrder(records,sort='platform',phones=[]){
    const rows=(Array.isArray(records)?records:[]).map((record,index)=>({record,index}));
    if(!['phone','code','urgency'].includes(sort))return rows.map(row=>row.record);
    const compareCode=(a,b)=>pickupCodeCompare({...a,id:''},{...b,id:''});
    const urgency=record=>{if(pickupAttention(record))return -Infinity;const clock=lockerTiming(record),deadline=Date.parse(record?.locker_timing?.deadline_at);return clock?.kind==='estimated'&&record.locker_timing.stale===false&&deadline>Date.now()?deadline:Infinity;};
    rows.sort((a,b)=>(sort==='phone'?pickupRecipientGroup(a.record,phones).rank-pickupRecipientGroup(b.record,phones).rank:sort==='urgency'?urgency(a.record)-urgency(b.record):0)||compareCode(a.record,b.record)||a.index-b.index);
    return rows.map(row=>row.record);
  }
  function pickupItemTitle(record){
    const title=typeof record?.title==='string'?record.title.trim().replace(/\s+/g,' '):'';
    if(!title)return '';
    const generic=new Set(['包裹','快递','待核对包裹','平台包裹','平台订单信息','商品信息','商品信息待补充']);
    for(const platform of ['菜鸟','菜鸟裹裹','丰巢','京东','拼多多','淘宝','天猫'])for(const suffix of ['','订单','包裹','快递'])generic.add(platform+suffix);
    const carrier=typeof record?.carrier==='string'?record.carrier.trim():'';
    if(carrier)for(const suffix of ['','包裹','快递'])generic.add(carrier+suffix);
    if(generic.has(title)||title===record?.tracking_number)return '';
    return title;
  }
  root.FamilyParcelLogic=Object.freeze({canonicalPhone,readPhoneVisibility,phoneDescriptor,phoneDisplay,enabled,activeAccounts,pausedAccounts,authorized,ready,needsReauthorization,queryHealth,scopedPickupSourceReady,scopedSourcePaused,retiredSourcePaused,sourceQueryHealth,verifiedPickupNote,queryCoverageText,queryIssues,familyQueryFailures,familyQueryLabel,accountAttention,loginState,loggedIn,filterFamilyByConnection,readPickupLayout,shortQueryTime,effectivePickupLayout,pickupSourceAssessment,accountHealthSummary,syncFeedback,familyProviders,availableFamilyProviders,accountsForPhone,unassignedAccounts,filterFamilyPhones,accountState,connections,chooseConnection,familyQueue,phoneForAccount,remainingSeconds,parsePhoneImport,timelineEntries,currentTransportEvent,eventStages,timestampText,transportTimeMillis,completionEvidenceKind,completionDate,completedGroups,historicalPending,phoneParcelSummary,browserPoint,pickupTypes,recipientPhoneIds,pickupSources,pickupAttention,lockerTiming,locationName,originalLocations,mappedLocation,groupedPickupSources,pickupPoints,matchesPickupFilters,pickupCodeCompare,filterParcels,logisticsDisplay,orderDisplayRows,pickupWarning,pickupAction,currentPickup,pickupRecord,pickupVerification,displayPickupCode,uncertainPickup,pickupHomeModel,pickupItemTitle,readPickupPresentation,pickupRecipientGroup,pickupDisplayOrder,queryScheduleText,refreshProgress,parcelBusinessIndex,refreshBusinessChanges});
  if(typeof document==='undefined')return;

  const L=root.FamilyParcelLogic,cooldowns=new Map();let trustedLan=false;
  const attentionRetries=new Set();let activeAttentionView=null;
  let refreshSubmitting=false,refreshReceipt=null,refreshReceiptTimer=null,initialWebVersion='',refreshChangeSession=null;
  const esc=value=>escapeHtml(value),byId=id=>document.getElementById(id);
  const scheduleNote='这是后台最早查询计划，排队、平台延迟或限流时可能延后；实际结果以账号最后成功和来源账号查询时间为准。';
  function lockerClockMarkup(record,detail=false){const clock=L.lockerTiming(record);if(clock&&lockerClockRenderTimer===null)lockerClockRenderTimer=setTimeout(()=>{lockerClockRenderTimer=null;scheduleLockerClock();},0);return clock?`<span class="locker-clock" data-locker-clock="${esc(record.id)}"${detail?' data-locker-detail="true"':''} title="${esc(clock.detail)}">${esc(detail?clock.detail:clock.caption)}</span>`:'';}
  let lockerClockTimer=null,lockerClockRenderTimer=null;
  function scheduleLockerClock(){clearTimeout(lockerClockTimer);lockerClockTimer=null;if(document.visibilityState==='hidden'||!document.querySelectorAll('[data-locker-clock]').length)return;lockerClockTimer=setTimeout(()=>{const records=new Map((state.parcels||[]).map(p=>[p.id,p]));document.querySelectorAll('[data-locker-clock]').forEach(element=>{const clock=L.lockerTiming(records.get(element.dataset.lockerClock));element.textContent=clock?(element.dataset.lockerDetail?clock.detail:clock.caption):'';element.title=clock?.detail||'';});scheduleLockerClock();},60050-Date.now()%60000);}
  document.addEventListener('visibilitychange',scheduleLockerClock);
  function renderRefreshStatus(value=state){
    const accounts=(Array.isArray(value.accounts)?value.accounts:[]).filter(L.enabled),progress=L.refreshProgress(value.refresh);
    const health=L.accountHealthSummary(accounts),message=[progress.active||value.refresh?.state==='failed'?progress.text:'',health].filter(Boolean).join('；');
    byId('health-banner').textContent=message;byId('health-banner').classList.toggle('hidden',!message);
    byId('refresh-icon').classList.toggle('spinning',progress.active||value.running===true||accounts.some(account=>account.status==='syncing'));
    byId('footer-status').textContent=accounts.length?`${accounts.filter(account=>account.status==='ready').length} / ${accounts.length} 个账号查询正常 · ${L.queryScheduleText(value)}`:'连接平台后，开始真实联网查询';
    byId('footer-status').title=scheduleNote;
    const syncing=progress.active||value.running===true||accounts.some(account=>account.status==='syncing');
    byId('pickup-sync-state').textContent=syncing?(progress.active&&Number.isInteger(value.refresh?.total)&&value.refresh.total>0?`正在查询平台 · ${value.refresh.completed||0} / ${value.refresh.total} 个账号`:'后台正在查询平台，已有取件码继续显示'):progress.text?progress.text+(value.refresh?.completed_at?' · '+L.shortQueryTime(value.refresh.completed_at):''):accounts.some(account=>account.last_success)?'显示已取得的取件信息':'连接平台后，取件码会显示在这里';
    if(refreshChangeSession&&Date.now()>refreshChangeSession.expires){refreshChangeSession=null;byId('refresh-changes').classList.add('hidden');}
    if(refreshChangeSession&&value.refresh?.id===refreshChangeSession.id){
      refreshChangeSession.seen=true;
      // A completed receipt can remain in the exported feed while later automatic
      // account queries run. Freeze the first matching terminal business result.
      if(!refreshChangeSession.terminal){const changes=L.refreshBusinessChanges(refreshChangeSession.before,value.parcels),summary=byId('refresh-changes');
        if(changes){summary.textContent=(progress.active?'已返回结果：':'本轮结果：')+changes.text;summary.classList.remove('hidden');}
        refreshChangeSession.terminal=['completed','failed'].includes(value.refresh.state);
      }
    }else if(refreshChangeSession){byId('refresh-changes').classList.add('hidden');if(refreshChangeSession.seen&&value.refresh?.id)refreshChangeSession=null;}
    const attention=L.accountAttention(value),notice=byId('pickup-account-issue');notice.classList.toggle('hidden',!attention.pickup_count);notice.textContent=`取件提醒 · ${attention.pickup_count}`;notice.setAttribute('aria-label',`${attention.pickup_count} 个账号的当前取件信息可能受影响，查看提醒`);notice.title='这里按账号计数，不是包裹件数；查询异常不代表取件码失效。';
    renderAccountAttention(attention);
    renderRefreshButton(value);
    renderWebVersion(value);
    byId('diagnostic-summary').textContent=[health,L.queryScheduleText(value),scheduleNote].filter(Boolean).join('。');
  }
  function renderServiceInfo(value){
    byId('service-info').textContent=`版本 ${value.version||'未知'} · ${L.queryScheduleText(value,state)} · ${value.mode||'后台服务'}。排队或限流时可能延后。`;
    byId('service-info').title=scheduleNote;
  }
  function renderRefreshButton(value=state){
    const button=byId('refresh'),label=byId('refresh-label');
    const active=value.refresh?.state==='queued'?'已排队':value.refresh?.state==='running'||value.running===true||(value.accounts||[]).some(account=>L.enabled(account)&&account.status==='syncing')?'查询中':'';
    const text=refreshSubmitting?'提交中…':active||refreshReceipt?.label||'查询平台';
    label.textContent=text;button.disabled=refreshSubmitting;button.setAttribute('aria-busy',String(refreshSubmitting));
    button.setAttribute('aria-label',refreshSubmitting?'正在提交平台查询请求':active?`${active}，点击查看最新受理反馈`:'向平台查询');
    button.title=refreshSubmitting?'请求正在提交，请稍候':active?'平台查询仍在进行，已有取件码继续显示。':refreshReceipt?.message||'向平台查询';
    button.dataset.feedback=refreshSubmitting?'submitting':active?'running':refreshReceipt?.kind||'';
    byId('refresh-icon').classList.toggle('spinning',refreshSubmitting||!!active);
  }
  function rememberRefreshReceipt(label,kind,message){
    clearTimeout(refreshReceiptTimer);refreshReceipt={label,kind,message};renderRefreshButton();
    refreshReceiptTimer=setTimeout(()=>{refreshReceipt=null;refreshReceiptTimer=null;renderRefreshButton();},4000);
  }
  function renderWebVersion(value){
    const version=typeof value?.version==='string'&&/^\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?$/.test(value.version)?value.version:'';
    if(!version)return;
    if(!initialWebVersion){initialWebVersion=version;byId('web-version-notice').classList.add('hidden');return;}
    const banner=byId('web-version-notice');banner.classList.toggle('hidden',version===initialWebVersion);
    if(version!==initialWebVersion)byId('web-version-message').textContent=`网页服务已更新至 ${version}。当前操作可继续，方便时再刷新。`;
  }
  async function requestRefresh(){
    if(refreshSubmitting)return;
    const before=L.parcelBusinessIndex(state.parcels),baselineReady=typeof state.generated_at==='string'&&Number.isFinite(Date.parse(state.generated_at)),previousSession=refreshChangeSession;
    refreshChangeSession=null;byId('refresh-changes').classList.add('hidden');
    refreshSubmitting=true;refreshReceipt=null;clearTimeout(refreshReceiptTimer);renderRefreshButton();
    try{const response=await api('/api/sync',{}),message=L.syncFeedback(response);toast(message);
      const cooldown=response?.status==='cooldown'||response?.cooldown===true;
      const label=response?.status==='queued'?'已排队':response?.status==='coalesced'||response?.coalesced===true?'已合并':cooldown?'稍后再试':response?.accepted===true?'已受理':'已提交';
      rememberRefreshReceipt(label,cooldown?'cooldown':'accepted',message);
      const requestId=response?.refresh?.id||response?.refresh_id||response?.task_id||response?.id;
      if(!cooldown&&response?.accepted===true&&response?.coalesced!==true&&response?.status!=='coalesced'&&baselineReady&&typeof requestId==='string'&&/^[A-Za-z0-9_-]{1,100}$/.test(requestId))refreshChangeSession={id:requestId,before,seen:false,expires:Date.now()+600000};
      else if((response?.coalesced===true||response?.status==='coalesced')&&previousSession?.id===requestId&&['queued','running'].includes(response?.refresh?.state))refreshChangeSession=previousSession;
      try{await load();}catch{toast(message+'；最新清单暂未读取，已有包裹继续保留。');}return response;
    }
    catch(error){const message=error.message||'刷新请求未完成，已有包裹继续保留。';toast(message);rememberRefreshReceipt('请求未完成','error',message);}
    finally{refreshSubmitting=false;renderRefreshButton();}
  }
  let phonesVisible=true;try{phonesVisible=L.readPhoneVisibility(root.localStorage);}catch{}
  function phoneAttributes(value,context='',prefix='',suffix=''){
    const data=L.phoneDescriptor(value,context);
    return `data-phone-full="${esc(data.full)}" data-phone-masked="${esc(data.masked)}" data-phone-kind="${esc(data.kind)}" data-phone-prefix="${esc(prefix)}" data-phone-suffix="${esc(suffix)}" title="${esc(data.hint)}"`;
  }
  function phoneMarkup(value,context=''){return `<span data-phone ${phoneAttributes(value,context)}>${esc(L.phoneDisplay(value,phonesVisible,context))}</span>`;}
  function phoneAria(value,prefix='',suffix=''){return `data-phone-aria ${phoneAttributes(value,'recipient',prefix,suffix)} aria-label="${esc(prefix+L.phoneDisplay(value,phonesVisible)+suffix)}"`;}
  function phoneOption(phone){return `<option value="${esc(phone.id)}" data-phone ${phoneAttributes(phone.phone,'recipient',(phone.owner||'未命名家人')+' · ')}>${esc((phone.owner||'未命名家人')+' · '+L.phoneDisplay(phone.phone,phonesVisible))}</option>`;}
  function phoneTextMarkup(title){
    const known=new Set([...(state.phones||[]).map(phone=>L.canonicalPhone(phone.phone)),...(state.accounts||[]).map(account=>L.canonicalPhone(account.phone_full||account.phone))].filter(Boolean));
    let cursor=0,markup='';const pattern=/(^|[^0-9])(1[0-9]{10})(?![0-9])/g;
    for(const match of String(title).matchAll(pattern)){
      if(!known.has(match[2]))continue;const start=match.index+match[1].length;
      markup+=esc(String(title).slice(cursor,start))+phoneMarkup(match[2]);cursor=start+match[2].length;
    }
    return markup+esc(String(title).slice(cursor));
  }
  function setModalTitle(node,title){node.innerHTML=phoneTextMarkup(title);}
  function familyIdentityMarkup(phone){
    return `<div class="family-identity"><h3>${esc(phone.owner||'未命名家人')}</h3><p class="phone-number">${phoneMarkup(phone.phone)}</p></div>`;
  }
  function familyNoteMarkup(value){
    const note=String(value||'').trim();if(!note)return '';
    const label='<span class="family-note-label">备注</span>',content=phoneTextMarkup(note);
    if(Array.from(note).length<=34&&!note.includes('\n'))return `<p class="family-note">${label}<span>${content}</span></p>`;
    return `<details class="family-note family-note-fold"><summary>${label}<span class="family-note-preview">${content}</span><span class="family-note-toggle" aria-hidden="true"></span></summary><p>${content}</p></details>`;
  }
  function parcelIdentityMarkup(record){
    const owner=phoneTextMarkup(record.owner||'归属待确认');
    const number=record.phone||record.phone_full?phoneMarkup(record):'收件号码待确认';
    return `<div class="parcel-identity"><strong>${owner}</strong><span class="parcel-number">${number}</span></div>`;
  }
  function refreshPhoneVisibility(){
    for(const node of document.querySelectorAll('[data-phone],[data-phone-aria]')){
      const value={phone:node.dataset.phoneMasked,phone_full:node.dataset.phoneFull,phone_display_kind:node.dataset.phoneKind};
      const text=(node.dataset.phonePrefix||'')+L.phoneDisplay(value,phonesVisible)+(node.dataset.phoneSuffix||'');
      if(node.hasAttribute('data-phone-aria'))node.setAttribute('aria-label',text);else node.textContent=text;
    }
    for(const button of document.querySelectorAll('[data-action="toggle-phone-visibility"]')){
      button.setAttribute('aria-pressed',String(phonesVisible));button.setAttribute('aria-label',phonesVisible?'隐藏手机号':'显示手机号');
      button.title=phonesVisible?'隐藏展示中的手机号；登录输入不受影响':'显示已明确提供的号码；平台仅有脱敏号时仍保持脱敏';
      const label=button.querySelector('[data-phone-toggle-label]');if(label)label.textContent=phonesVisible?'隐藏号码':'显示号码';
      button.classList.toggle('phones-hidden',!phonesVisible);
    }
  }
  function togglePhoneVisibility(){phonesVisible=!phonesVisible;try{root.localStorage?.setItem(phoneVisibilityKey,String(phonesVisible));}catch{}refreshPhoneVisibility();}
  const currentPhones=()=>{
    const accounts=new Map((state.accounts||[]).map(account=>[account.id,account]));
    return (Array.isArray(state.phones)?state.phones:[]).map(phone=>{
      const connections=(phone.connections||[]).filter(connection=>!accounts.get(connection.account_id)?.phone_id||accounts.get(connection.account_id).phone_id===phone.id).map(connection=>({...connection,
        has_credentials:connection.has_credentials??accounts.get(connection.account_id)?.has_credentials,
      }));
      for(const account of L.accountsForPhone(phone,state.accounts,'fengchao'))if(!connections.some(c=>c.account_id===account.id))connections.push({...account,account_id:account.id});
      return {...phone,connections};
    });
  };
  const currentOrders=()=>L.orderDisplayRows(state.orders,state.parcels);
  function parcelFilters(){return {owner:byId('owner-filter').value,search:byId('search').value,phoneId:byId('phone-filter').value,type:byId('pickup-type-filter').value,place:byId('pickup-place-filter').value,sort:byId('pickup-sort').value};}
  function fillSelect(select,options,placeholder,missingLabel){
    const previous=select.value,items=[...options];
    if(previous&&!items.some(item=>item.value===previous))items.push({value:previous,label:missingLabel});
    const html=`<option value="">${esc(placeholder)}</option>`+items.map(item=>item.phone?phoneOption(item.phone):`<option value="${esc(item.value)}">${esc(item.label)}</option>`).join('');
    if(select.innerHTML!==html)select.innerHTML=html;select.value=previous;
  }
  let pickupLayout='auto',familyMode='all',pickupPresentation={mode:'cards',sort:'platform'};try{pickupLayout=L.readPickupLayout(root.localStorage);pickupPresentation=L.readPickupPresentation(root.localStorage);}catch{}
  function applyPickupLayout(){
    const size=parseFloat(root.getComputedStyle?.(document.documentElement)?.fontSize)||16,layout=L.effectivePickupLayout(pickupLayout,root.innerWidth||1024,size);
    byId('pickup-list').dataset.layout=layout.mode;byId('pickup-layout').value=pickupLayout;byId('pickup-layout-note').textContent=layout.note;byId('pickup-layout-note').classList.toggle('hidden',!layout.note);
    const presentation=document.getElementById('pickup-presentation-button');if(presentation)presentation.title=layout.note||'显示模式、家人分组与取件码排序';
    return layout;
  }
  function accountHealthMarkup(account,compact=false){
    const health=L.queryHealth(account),attempt=L.shortQueryTime(account.last_attempt),success=L.shortQueryTime(account.last_success);
    return `<div class="query-health-detail ${esc(health.tone)}"><div class="query-health-title"><strong>${esc(names[account.provider]||account.provider||'平台')} · ${esc(health.label)}</strong><span class="query-health-times">尝试${esc(attempt)} · 成功${esc(success)}</span></div><p class="query-health-reason">${esc(health.reason)} <span class="query-health-action">建议：${esc(health.action)}</span></p>${compact?'':`<button type="button" class="text-button" data-action="manage-family-account" data-id="${esc(account.id)}">查看此账号 →</button>`}</div>`;
  }
  function attentionItemsMarkup(items){
    return items.map(item=>{
      const account=(state.accounts||[]).find(account=>account.id===item.account_id);if(!account)return '';
      const labels={login:'重新登录',verify:'完成验证',retry:'重试查询',inspect:'查看原因'},busy=attentionRetries.has(item.account_id);
      const impact=item.impact==='pickup'?'可能影响待取':item.impact==='coverage'?'留意新件覆盖':'查询说明';
      return `<article class="attention-item" data-tone="${item.tone}"><div class="attention-item-heading"><span class="pill ${Object.hasOwn(names,account.provider)?account.provider:''}">${esc(names[account.provider]||account.provider)}</span><strong>${esc(item.title)}</strong><span class="attention-impact">${impact}</span></div><p class="attention-account">${phoneTextMarkup(account.owner||account.label||'未归属账号')} · ${accountPhoneMarkup(account)}</p><p class="attention-reason">${esc(item.reason)}</p><p class="attention-times">尝试 ${esc(L.shortQueryTime(item.last_attempt))} · 成功 ${esc(L.shortQueryTime(item.last_success))}</p><div class="attention-actions"><button type="button" class="${item.action==='inspect'?'secondary':'primary'}" data-action="attention-action" data-id="${esc(item.account_id)}" data-attention-action="${item.action}" ${busy?'disabled':''}>${busy?'正在提交…':labels[item.action]}</button>${item.action==='inspect'?'':`<button type="button" class="text-button" data-action="attention-reason" data-id="${esc(item.account_id)}">查看原因</button>`}</div></article>`;
    }).join('');
  }
  function renderAccountAttention(model=L.accountAttention(state)){
    const center=byId('attention-center'),badge=byId('attention-count'),details=byId('attention-details'),body=byId('attention-items');
    const urgent=model.action_count>0||model.pickup_count>0;
    center.dataset.tone=urgent?'warning':'info';badge.textContent=model.action_count?`${model.action_count} 个账号需处理`:urgent?'有取件提醒':'暂无需处理';
    byId('attention-intro').textContent=model.pickup_count?`${model.pickup_count} 个账号的当前待取信息可能更新不全，请核对。`:model.coverage_count?`${model.coverage_count} 个账号可能漏查新件，已有取件码和包裹继续保留。`:'当前没有需要本人处理的连接或取件提示。';
    details.classList.toggle('hidden',!model.items.length);byId('attention-summary').textContent=(urgent?'查看处理事项':'查看查询说明')+`（${model.items.length} 个账号）`;
    const html=attentionItemsMarkup(model.items);if(body.innerHTML!==html)body.innerHTML=html;
    if(activeAttentionView?.active&&byId('modal').open){const items=activeAttentionView.pickupOnly?model.items.filter(item=>item.impact==='pickup'):model.items;const host=document.getElementById('attention-modal-items');if(host){const content=attentionItemsMarkup(items)||'<p class="muted">此类提醒已更新，当前没有待处理事项。</p>';if(host.innerHTML!==content)host.innerHTML=content;}}
  }
  function showAccountAttention(pickupOnly=true){
    const model=L.accountAttention(state),items=pickupOnly?model.items.filter(item=>item.impact==='pickup'):model.items;
    modal(pickupOnly?'可能影响取件的提醒':'取件与连接提醒',`<p class="attention-modal-note">按账号列出可能影响，不表示这些包裹已确认失败；已有取件码保留。</p><div id="attention-modal-items">${attentionItemsMarkup(items)||'<p class="muted">当前没有此类提醒。</p>'}</div>`,{wide:true});
    const view={active:true,pickupOnly};activeAttentionView=view;modalCleanup=()=>{view.active=false;if(activeAttentionView===view)activeAttentionView=null;};
  }
  function showAttentionReason(accountId){
    const account=(state.accounts||[]).find(account=>account.id===accountId);if(!account)return;
    modal('查询原因 · '+(names[account.provider]||account.provider),accountHealthMarkup(account),{wide:true});
  }
  async function handleAttentionAction(accountId,action){
    const item=L.accountAttention(state).items.find(item=>item.account_id===accountId&&item.action===action),account=(state.accounts||[]).find(account=>account.id===accountId);
    if(!item||!account){toast('此账号提示已更新，请查看最新状态。');return;}
    if(action==='inspect'){showAttentionReason(accountId);return;}
    if(action==='login'||action==='verify'){await connect(accountId);return;}
    if(action!=='retry'||attentionRetries.has(accountId))return;
    if(!L.enabled(account)){toast('此账号已暂停，请在账号管理中查看。');return;}
    attentionRetries.add(accountId);renderAccountAttention();
    try{const result=await api(`/api/accounts/${encodeURIComponent(accountId)}/sync`,{});toast(L.syncFeedback(result));await load();}
    catch(error){toast(error.message||'本次查询请求未完成，已有包裹继续保留。');}
    finally{attentionRetries.delete(accountId);renderAccountAttention();}
  }
  function showQueryIssues(){
    const issues=L.queryIssues(state.accounts);
    modal('平台查询说明',issues.length?issues.map(account=>`<section class="query-account"><h3>${phoneTextMarkup(account.label||names[account.provider]||'平台账号')}</h3>${accountHealthMarkup(account)}</section>`).join(''):'<p class="muted">当前启用的账号没有需要处理的查询提示。</p>',{wide:true});
  }
  function showParcelSources(id){
    const record=(state.parcels||[]).find(record=>record.id===id);if(!record)return;
    const assessment=L.pickupSourceAssessment(record,state.accounts),accounts=assessment.accountIds.map(id=>(state.accounts||[]).find(account=>account.id===id));
    modal('这件包裹的来源说明',`${assessment.sourceOnly?'<p class="source-confirmed-note">当前取件码已核对；其他范围的列表覆盖单独说明。</p>':''}${accounts.length?accounts.map(account=>accountHealthMarkup(account)).join(''):'<p class="muted">暂无对应账号的查询说明，请在包裹详情查看原始来源。</p>'}`,{wide:true});
  }
  function showFamilyQueryProblems(phoneId,provider){
    const phone=currentPhones().find(phone=>phone.id===phoneId),accounts=L.familyQueryFailures(L.accountsForPhone(phone||{id:phoneId},state.accounts).filter(account=>account.provider===provider));
    modal('查询问题 · '+(names[provider]||provider),accounts.length?accounts.map(account=>{const login=L.loginState(account),id=esc(account.id),auth=login.kind==='expired'||login.kind==='verification';return `<section class="query-account"><h3>${phoneTextMarkup(account.label||phone?.owner||'平台账号')}</h3>${accountHealthMarkup(account,true)}<div class="account-actions">${auth?`<button type="button" class="primary" data-action="connect" data-id="${id}">${login.kind==='verification'?'完成官方验证':'重新登录此账号'}</button>`:`<button type="button" class="secondary" data-action="family-query-retry" data-id="${id}" ${attentionRetries.has(account.id)?'disabled':''}>${attentionRetries.has(account.id)?'正在提交…':'重试此账号查询'}</button>`}</div></section>`;}).join(''):'<p class="muted">此号码的平台查询提示已更新，当前没有查询失败。</p>',{wide:true});
  }
  async function retryFamilyQuery(accountId,button){
    const account=(state.accounts||[]).find(account=>account.id===accountId);if(!account||!L.enabled(account)||!L.familyQueryFailures([account]).length||attentionRetries.has(accountId))return;
    const login=L.loginState(account);if(['expired','verification'].includes(login.kind)){await connect(accountId);return;}
    attentionRetries.add(accountId);button.disabled=true;button.textContent='正在提交…';
    try{const result=await api(`/api/accounts/${encodeURIComponent(accountId)}/sync`,{});toast(L.syncFeedback(result));await load();}
    catch(error){toast(error.message||'本次查询请求未完成，已有包裹继续保留。');}
    finally{attentionRetries.delete(accountId);button.disabled=false;button.textContent='重试此账号查询';}
  }
  function showPickupPresentation(){
    const view={active:true};
    modal('显示与排序',`<form id="pickup-presentation-form" class="pickup-presentation-form"><label for="pickup-view-mode">显示模式<select id="pickup-view-mode"><option value="cards">商品卡片 · 完整信息</option><option value="compact">取件模式 · 码和手机号</option></select></label><label for="pickup-view-sort">每个取件地点内<select id="pickup-view-sort"><option value="platform">保持平台顺序</option><option value="phone">按家人手机号分组，组内按码排序</option><option value="code">按取件码数字排序</option><option value="urgency">滞留及即将到时优先</option></select></label><label for="pickup-view-layout">卡片排列<select id="pickup-view-layout"><option value="auto">自动排列</option><option value="single">单列</option><option value="double">双列</option></select></label><p class="hint">号码组沿用家人页顺序；不确定归属的包裹单独显示。仅保存这台浏览器的显示偏好。</p><div class="button-row"><button type="submit" class="primary">应用显示</button><button type="button" id="pickup-presentation-cancel" class="secondary">取消</button></div></form>`);
    modalCleanup=()=>{view.active=false;};
    byId('pickup-view-mode').value=pickupPresentation.mode;byId('pickup-view-sort').value=pickupPresentation.sort;byId('pickup-view-layout').value=pickupLayout;
    byId('pickup-presentation-cancel').onclick=closeModal;
    byId('pickup-presentation-form').onsubmit=event=>{
      event.preventDefault();if(!view.active||!byId('modal').open)return;
      const mode=byId('pickup-view-mode').value,sort=byId('pickup-view-sort').value,layout=byId('pickup-view-layout').value;
      if(!['cards','compact'].includes(mode)||!['platform','phone','code','urgency'].includes(sort)||!['auto','single','double'].includes(layout))return;
      pickupPresentation={mode,sort};pickupLayout=layout;
      try{root.localStorage?.setItem('family-parcel-pickup-view',mode);root.localStorage?.setItem('family-parcel-pickup-order',sort);root.localStorage?.setItem('family-parcel-pickup-layout',layout);}catch{}
      closeModal();renderPickupHome();refreshPhoneVisibility();
    };
  }
  function setPickupMode(mode){
    if(!['cards','compact'].includes(mode))return;
    pickupPresentation={...pickupPresentation,mode};
    try{root.localStorage?.setItem('family-parcel-pickup-view',mode);}catch{}
    renderPickupHome();refreshPhoneVisibility();
  }
  function compactPickupPhone(record){
    const group=L.pickupRecipientGroup(record,state.phones);
    if(group.kind==='recipient')return phoneMarkup(group.phone.phone);
    if(group.kind==='ambiguous')return '<span class="pickup-phone-uncertain">多号码 · 归属待核对</span>';
    return record.phone||record.phone_full?phoneMarkup(record):'<span class="pickup-phone-uncertain">收件号码未确认</span>';
  }
  function pickupHomeCard(record,missing=false){
    missing=missing||!L.displayPickupCode(record);
    const attention=L.pickupAttention(record),verification=L.pickupVerification(record),uncertain=missing&&L.uncertainPickup(record),warning=L.pickupWarning(record)||[record.pickup_code_conflict?'取件码来源不一致':'',record.status_conflict?'取件状态来源不一致':'',record.owner_conflict?'收件归属待核对':'',record.carrier_conflict?'承运信息有冲突':'',record.manual_override_needs_review?'手工标记关联待核对':''].filter(Boolean).join('；'),id=esc(record.id);
    const sourceRows=(Array.isArray(record.sources)?record.sources:[]).filter(source=>source&&typeof source==='object'),providers=[...new Set(sourceRows.map(source=>source.provider).filter(Boolean))],accounts=new Set(sourceRows.map(source=>source.account_id).filter(Boolean));
    const sourceLabel=providers.map(provider=>names[provider]||provider).join(' / ')+(accounts.size>1?` · ${accounts.size} 个账号合并`:'');
    let thumbnail='';try{const u=new URL(record.thumbnail_url);if(u.protocol==='https:'&&!u.username&&!u.password&&!u.port&&!u.hash&&['img.pddpic.com','commimg.pddpic.com','funimg.pddpic.com','images.pinduoduo.com'].includes(u.hostname))thumbnail=u.href;}catch{}
    const itemTitle=L.pickupItemTitle(record),itemMarkup=`<div class="pickup-item${thumbnail?' pickup-item-with-image':''}${itemTitle?'':' pickup-item-unknown'}">${thumbnail?`<img class="pickup-product-thumbnail" src="${esc(thumbnail)}" alt="商品缩略图" loading="lazy" decoding="async" referrerpolicy="no-referrer" width="48" height="48">`:''}<p class="pickup-item-title">${esc(itemTitle||(thumbnail?'商品预览':'商品信息待补充'))}</p></div>`,assessment=L.pickupSourceAssessment(record,state.accounts);
    const sourceNote=L.verifiedPickupNote(assessment);
    const panelTag=missing?'div':'button',panel=`<${panelTag}${missing?'':' type="button" data-action="copy-pickup-code" data-id="'+id+'" aria-label="复制取件码"'} class="pickup-panel${attention?' pickup-retained':''}">${attention?`<div class="pickup-attention" role="status"><span aria-hidden="true">!</span>${esc(attention.label)}</div>`:''}${record.pickup_code_needs_review?'<span class="pickup-label">最后有效码 · 待核对</span>':''}${missing?'<strong class="pickup-empty">'+(uncertain?'收件记录':'暂无取件码')+'</strong>':`<strong class="pickup-code">${esc(record.pickup_code)}</strong><svg class="copy-code-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="8" y="8" width="12" height="13" rx="2"></rect><path d="M16 8V4a1 1 0 0 0-1-1H4a1 1 0 0 0-1 1v12a1 1 0 0 0 1 1h4"></path></svg>`}${verification&&!uncertain?`<span class="pickup-home-verification">${esc(verification.label)}</span>`:''}${lockerClockMarkup(record)}${warning?`<span class="pickup-home-verification">${esc(warning)}</span>`:''}</${panelTag}>`;
    const receiptTime=uncertain?L.transportTimeMillis(verification.event_time):null,receiptCaption=uncertain?verification.label.replace('取走待核实','取走未确认'):'';
    const content=uncertain?`<div class="pickup-uncertain-status">${esc(receiptCaption)}${receiptTime!==null?`<time>物流节点 ${esc(new Date(receiptTime+8*3600000).toISOString().slice(5,16).replace('T',' '))}</time>`:''}${warning?`<span>${esc(warning)}</span>`:''}</div>`:panel;
    if(pickupPresentation.mode==='compact')return `<article class="pickup-home-card pickup-only-card${!missing&&String(record.pickup_code||'').trim().length>10?' pickup-only-long':''}${missing?' pickup-home-missing':''}"><button type="button" class="pickup-only-heading pickup-only-detail-heading" data-action="detail" data-id="${id}" aria-label="查看包裹详情" title="查看包裹详情"><span class="pickup-only-phone">${compactPickupPhone(record)}</span><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"></circle><path d="M12 10v6M12 7h.01"></path></svg></button>${content}</article>`;
    return `<article class="pickup-home-card${!missing&&/^[0-9][0-9-]{10,}$/.test(String(record.pickup_code||''))?' pickup-code-long':''}${missing?' pickup-home-missing':''}">${parcelIdentityMarkup(record)}${itemMarkup}${content}<div class="pickup-home-footer"><button type="button" class="pickup-source-button" data-action="parcel-source-health" data-id="${id}">${esc([record.carrier,sourceLabel].filter(Boolean).join(' · ')||'来源详情')}</button><button type="button" class="text-button pickup-detail-button" data-action="detail" data-id="${id}">详情</button></div>${sourceNote?`<p class="pickup-source-note">${esc(sourceNote)}</p>`:''}</article>`;
  }
  document.addEventListener('error',event=>{
    const image=event.target;if(image?.tagName!=='IMG'||!image.classList?.contains('pickup-product-thumbnail'))return;
    const box=image.closest('.pickup-item'),label=box?.querySelector('.pickup-item-title');
    image.remove();box?.classList.remove('pickup-item-with-image');
    if(label?.textContent==='商品预览')label.textContent='商品信息待补充';
  },true);
  function placeTheme(name){let value=0;const text=String(name);for(let index=0;index<text.length;index++)value=(Math.imul(value,31)+text.charCodeAt(index))|0;return ['peach','mint','lilac','sky','sand'][((value%5)+5)%5];}
  function renderPickupHome(){
    const place=byId('pickup-home-place'),phone=byId('pickup-home-phone'),host=byId('pickup-list'),logic=L.pickupHomeModel(state.parcels),open=host.querySelector('.missing-pickup-codes:not(.unconfirmed-pickups)')?.open===true,unconfirmedOpen=host.querySelector('.unconfirmed-pickups')?.open===true;
    const shortFilters=(host.clientWidth||root.innerWidth||1024)<280;
    const places=[...new Set(logic.current.map(L.locationName).filter(Boolean))].sort((a,b)=>a.localeCompare(b,'zh-CN'));
    fillSelect(place,places.map(value=>({value,label:value})),shortFilters?'地点':'全部地点','原地点（暂无待取）');
    fillSelect(phone,(state.phones||[]).map(value=>({value:value.id,phone:value})),shortFilters?'家人':'全家人','原号码（暂无匹配）');
    const chips=byId('pickup-place-chips');
    const chip=(value,label,count)=>`<button type="button" data-action="pickup-place" data-place="${esc(value)}" title="${esc(label)}" aria-pressed="${String(place.value===value)}" class="place-chip${place.value===value?' selected':''}"><span>${esc(label)}</span><strong>${count}</strong></button>`;
    const all=L.pickupHomeModel(state.parcels,{phoneId:phone.value}).current.filter(record=>!phone.value||L.recipientPhoneIds(record).includes(phone.value));
    const chipsHtml=chip('','全部',all.length)+places.map(value=>chip(value,value,all.filter(record=>L.locationName(record)===value).length)).join('')+(place.value&&!places.includes(place.value)?chip(place.value,place.value+'（暂无待取）',0):'');if(chips.innerHTML!==chipsHtml)chips.innerHTML=chipsHtml;
    for(const [id,mode]of [['pickup-mode-cards','cards'],['pickup-mode-compact','compact']]){byId(id).classList.toggle('selected',pickupPresentation.mode===mode);byId(id).setAttribute('aria-pressed',String(pickupPresentation.mode===mode));}
    const model=L.pickupHomeModel(state.parcels,{place:place.value,phoneId:phone.value}),filtered=!!(place.value||phone.value);
    byId('pickup-home-count').textContent=(filtered?`显示 ${model.confirmedCount} / ${model.totalConfirmed} 件待取`:`当前待取 ${model.totalConfirmed} 件`);
    const overview=byId('pickup-overview');if(overview){
      const waiting=model.current||[];const retained=waiting.filter(r=>!!L.pickupAttention(r)).length;
      overview.innerHTML=`<div><span>现在可取</span><strong>${model.confirmedCount}<small>件</small></strong></div><div><span>取件门店</span><strong>${new Set(waiting.map(L.locationName).filter(Boolean)).size}<small>处</small></strong></div><div class="${retained?'is-urgent':''}"><span>平台滞留提醒</span><strong>${retained}<small>件</small></strong></div>`;
    }
    byId('historical-filter-count').textContent=model.historical.length;
    const history=byId('pickup-history-link');history.classList.add('hidden');
    applyPickupLayout();host.dataset.presentation=pickupPresentation.mode;
    const groups=records=>{
      const grouped=new Map();for(const record of records){const name=L.locationName(record)||'取件地点待补充';if(!grouped.has(name))grouped.set(name,[]);grouped.get(name).push(record);}
      return [...grouped].map(([name,items])=>{
        const sorted=L.pickupDisplayOrder(items,pickupPresentation.sort,state.phones);
        let cards=`<div class="pickup-code-grid">${sorted.map(record=>pickupHomeCard(record)).join('')}</div>`;
        if(pickupPresentation.sort==='phone'){
          const phoneGroups=new Map();for(const record of sorted){const group=L.pickupRecipientGroup(record,state.phones);if(!phoneGroups.has(group.key))phoneGroups.set(group.key,{...group,items:[]});phoneGroups.get(group.key).items.push(record);}
          cards=[...phoneGroups.values()].map(group=>`<section class="pickup-phone-group"><h3 class="pickup-phone-heading"><span>${group.kind==='recipient'?phoneMarkup(group.phone.phone):group.kind==='ambiguous'?'多号码 · 归属待核对':'收件号码未确认'}</span><small>${group.items.length} 件</small></h3><div class="pickup-code-grid">${group.items.map(record=>pickupHomeCard(record)).join('')}</div></section>`).join('');
        }
        return `<section class="pickup-location-group" data-place-theme="${placeTheme(items[0]?.location_group_id||name)}"><h2><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 10c0 6-8 11-8 11S4 16 4 10a8 8 0 0 1 16 0Z"></path><circle cx="12" cy="10" r="2.5"></circle></svg><span>${esc(name)}</span><small>${items.length} 件</small><button type="button" class="text-button place-manage-link" data-action="manage-pickup-places" data-place="${esc(name==='取件地点待补充'?'':name)}" aria-label="整理取件地点：${esc(name)}">整理地点</button></h2>${cards}</section>`;
      }).join('');
    };
    const historyCount=L.filterParcels(model.historical,{place:place.value,phoneId:phone.value}).length;
    const links=(model.review.length?`<p class="hint"><button type="button" class="text-button" data-action="show-pickup-review">状态待核对 ${model.review.length} 条 · 查看来源 →</button></p>`:'')+(historyCount?`<p class="hint"><button type="button" class="text-button" data-action="show-historical">查看收件记录 ${historyCount} 条 →</button></p>`:'');
    if(!model.visible.length){
      const connected=(state.accounts||[]).some(account=>account.has_credentials||account.last_success);
      host.innerHTML=`<div class="pickup-empty-state"><img class="empty-illustration" src="/static/assets/illustrations/package_3d.png" width="88" height="88" alt="" aria-hidden="true"><h2>${filtered?'本次筛选未查到明确待取':connected?'本次未查到明确待取':'先连接全家的平台'}</h2><p>${filtered?'换个地点或家人查看。':connected?'已取得的物流和旧收件记录保留在「物流」。':'在「家人」添加号码并连接平台，取件码会按地点汇总。'}</p><button type="button" class="secondary" ${filtered?'data-action="reset-pickup-home"':connected?'data-nav="logistics"':'data-nav="family"'}>${filtered?'清除筛选':connected?'查看物流':'连接平台'}</button></div>${links}`;return;
    }
    host.innerHTML=groups(model.visible)+links;
  }
  async function copyPickupCode(id,button){
    const record=(state.parcels||[]).find(record=>record.id===id);
    if(!record||!L.currentPickup(record)||!L.displayPickupCode(record)){toast('当前没有可复制的取件码，请到详情核对。');return;}
    try{await root.navigator.clipboard.writeText(String(record.pickup_code));toast('取件码已复制');if(button){button.classList.add('copy-succeeded');button.setAttribute('aria-label','取件码已复制');setTimeout(()=>{button.classList.remove('copy-succeeded');button.setAttribute('aria-label','复制取件码');},2200);}}catch{toast('未能复制，请长按取件码手动复制。');}
  }
  function refreshPickupFilters(isOrder=false){
    const phoneOptions=(state.phones||[]).filter(phone=>typeof phone.id==='string'&&phone.id).map(phone=>({value:phone.id,phone,label:`${phone.owner||'未命名家人'} · ${L.phoneDisplay(phone.phone,phonesVisible)}`}));
    fillSelect(byId('phone-filter'),[...phoneOptions,{value:'__unlinked__',label:'未明确关联号码'}],'全部收件号码','已移除的号码（当前无匹配）');
    const type=byId('pickup-type-filter').value,places=new Set();
    for(const record of state.parcels||[])for(const point of L.pickupPoints(record))if(!type||point.type===type)places.add(point.place);
    const options=[...places].sort((a,b)=>a.localeCompare(b,'zh-CN')).map(place=>({value:place,label:place}));
    if(!type||type==='missing')options.push({value:'__missing__',label:'取件地点待补充'});
    fillSelect(byId('pickup-place-filter'),options,'全部具体地点','原选地点（当前无匹配）');
    for(const id of ['pickup-type-filter','pickup-place-filter','pickup-sort'])byId(id).disabled=isOrder;
    const note=isOrder?'订单尚无真实运单，取件点和取件码筛选暂不适用。':'号码按来源明确提供的完整收件号码关联；隐私号或掩码无法确认时，列入“未明确关联号码”。';
    if(byId('pickup-filter-note').textContent!==note)byId('pickup-filter-note').textContent=note;
  }
  function filterSummary(count,isOrder=false){const message=`当前显示 ${count} ${isOrder?'条订单':'件包裹'}${isOrder?'':' · 同一包裹的多个来源只计一件'}`;if(byId('filter-summary').textContent!==message)byId('filter-summary').textContent=message;
    const filters=parcelFilters(),phone=(state.phones||[]).find(phone=>phone.id===filters.phoneId),parts=[filters.place?esc(filters.place):'',phone?phoneTextMarkup(phone.owner||'家人')+' · '+phoneMarkup(phone.phone):filters.phoneId==='__unlinked__'?'未明确关联号码':'',filters.owner?phoneTextMarkup(filters.owner):''].filter(Boolean),node=byId('logistics-context');
    node.classList.toggle('hidden',!parts.length);node.innerHTML=parts.length?`<span>当前范围：${parts.join(' · ')}</span><button type="button" class="text-button" data-action="reset-pickup-filters">清除范围 ×</button>`:'';
  }
  function sourceLabel(source){return source.label||names[source.provider]||'未标注来源';}
  function pickupVerificationMarkup(record,includeTime=false){
    const action=L.pickupAction(record);if(action.kind==='records_only')return `<p class="hint">历史收件记录 · 暂无当前待取证据${action.reason?' · '+esc(action.reason):''}</p>`;if(action.kind==='review')return `<p class="hint">${esc(action.label)}${action.reason?' · '+esc(action.reason):''}</p>`;
    const verification=L.pickupVerification(record);if(!verification)return '';
    return `<aside class="pickup-verification-note" role="note"><strong>${esc(verification.label)}</strong><p>${esc(verification.message)}</p>${includeTime&&verification.event_time!==''?`<div class="pickup-verification-time">对应物流时间：<time>${esc(L.timestampText(verification.event_time))}</time></div>`:''}</aside>`;
  }
  function transportStageMarkup(record,event){
    const stages=L.eventStages(event),distinct=[...new Set(stages.map(item=>item.stage+(item.origin==='source'?'（平台原文）':item.origin==='derived'?'（轨迹识别）':'')))];
    const stationSigned=record.status==='pending'&&stages.some(item=>/签收/.test(item.stage))&&/代收点|驿站|暂存|入柜|凭取件码/.test(event?.text||'');
    const action=L.pickupAction(record),pickup=action.kind==='records_only'?'收件记录 · 未确认当前待取':action.kind==='review'?'状态待核对':L.pickupVerification(record)?'取走待核实':stationSigned?'代收点已收，待本人领取':({pending:'等待本人领取',in_transit:'运输中，尚未确认到站',collected:'已签收 / 已取',exception:'物流异常，需核对',unknown:'待确认'}[record.status]||'待确认');
    return `<div class="transport-status-line">${distinct.length?`<span>物流节点：<strong>${esc(distinct.join(' / '))}</strong></span>`:''}<span>取件状态：<strong>${esc(pickup)}</strong></span></div>`;
  }
  function timelineMarkup(events,empty,label='物流时间'){
    const items=L.timelineEntries(events);
    if(!items.length)return `<p class="muted timeline-empty">${esc(empty)}</p>`;
    return `<ol class="timeline">${items.map(event=>`<li><div class="timeline-meta"><span class="event-time">${esc(label)}：<time>${esc(L.timestampText(event.time))}</time></span><div class="event-sources">${event.sources.length?event.sources.map(s=>`<span class="source-tag">${esc(sourceLabel(s))}</span>`).join(''):'<span class="source-tag">来源未标注</span>'}</div></div>${event.state_scope==='unmatched_lifecycle'?'<span class="source-tag">其他入柜批次 · 不参与当前取件状态</span>':''}${event.stages.length?`<div class="timeline-stages">${event.stages.map(item=>`<span class="transport-stage">${esc(item.stage)}<small>${item.origin==='source'?'平台原文':item.origin==='derived'?'轨迹识别':'来源未标注'}${item.label?' · '+esc(item.label):''}</small></span>`).join('')}</div>`:''}<p>${esc(event.text)}</p></li>`).join('')}</ol>`;
  }
  function sourcesMarkup(record){
    return (record.sources||[]).map(s=>`<li><strong>${esc(sourceLabel(s))}</strong><span class="query-time">来源账号查询：${esc(L.timestampText(s.seen_at,'暂无来源账号查询时间'))}${s.absent?' · 本次列表未返回':''}${s.status?' · '+esc(statusNames[s.status]||'状态待核对'):''}${s.status_raw?' · '+esc(s.status_raw):''}</span></li>`).join('');
  }
  function locationEvidenceMarkup(record){
    const display=L.locationName(record),originals=L.originalLocations(record);
    if(record.location_merge_reason==='manual'){
      const actual=[...new Set([record.location,...(Array.isArray(record.location_original_names)?record.location_original_names:[]),...L.pickupSources(record).map(source=>source.location)].filter(value=>typeof value==='string'&&value.trim()).map(value=>value.trim()))];
      return `<details class="source-evidence location-evidence" data-detail-key="location-evidence"><summary>原始地点与手工归一 <span>显示为：${esc(display)}</span></summary><p class="hint">仅统一当前待取的地点显示与筛选，未合并包裹或修改取件状态。</p><ul class="source-list">${actual.map(name=>`<li><strong>${esc(name)}</strong><span>本包裹平台原名</span></li>`).join('')}${(record.location_alias_sources||[]).filter(source=>source?.kind==='manual'&&typeof source.name==='string'&&!actual.includes(source.name)).map(source=>`<li><strong>${esc(source.name)}</strong><span>手工归一名称</span></li>`).join('')}</ul><button type="button" class="text-button" data-action="manage-pickup-places" data-place="${esc(display)}">查看或撤销地点归一</button></details>`;
    }
    if(!record.location_display||!originals.some(name=>name!==display))return '';
    return `<details class="source-evidence location-evidence" data-detail-key="location-evidence"><summary>查看平台原始地点 <span>${originals.length} 个原名</span></summary><ul class="source-list">${originals.map(name=>`<li><strong>${esc(name)}</strong></li>`).join('')}</ul></details>`;
  }
  function pickupSourcesMarkup(record){
    const groups=L.groupedPickupSources(record),warning=L.pickupWarning(record),historical=L.historicalPending(record);
    if(!groups.length&&!warning)return '';
    return `<details class="pickup-evidence" data-detail-key="pickup-evidence"><summary>取件码来源核对 <span>${groups.length} 个取件码 · 同码来源合并</span></summary>${warning?`<p class="pickup-warning" role="status">${esc(warning)}</p>`:''}<ul class="pickup-source-list">${groups.map(group=>{
      const chips=[...new Set(group.sources.map(sourceLabel))];
      const differentPlaces=group.locations.length>1;
      return `<li><div class="pickup-group-heading"><strong class="source-pickup-code">${esc(group.code)}</strong><div class="event-sources">${chips.map(label=>`<span class="source-tag">${esc(label)}</span>`).join('')}</div></div><p class="pickup-source-place">${differentPlaces?'来源地点不同，以下逐条保留':esc(group.locations[0]||'来源未提供具体取件点')}</p><div class="pickup-source-checks">${group.sources.map(source=>{
        const current=L.currentPickup(record)&&!historical&&!source.absent&&source.status!=='collected';
        const label=current&&source.eligible===true?'当前可取来源':current&&source.fallback_eligible===true?'最后有效待取码 · 来源查询异常':'历史信息 · 不作为当前取件依据';
        return `<div class="pickup-source-check"><p class="${current&&(source.eligible===true||source.fallback_eligible===true)?'pickup-source-current':'hint'}"><strong>${esc(sourceLabel(source))}</strong> · ${esc(label)}</p>${differentPlaces||!source.location||source.location!==group.locations[0]?`<p class="hint">平台原始地点：${esc(source.location||'来源未提供具体取件点')}</p>`:''}<div class="event-time">物流时间：<time>${esc(L.timestampText(source.event_at))}</time></div><div class="query-time">来源账号查询：<time>${esc(L.timestampText(source.seen_at,'暂无来源账号查询时间'))}</time></div></div>`;
      }).join('')}</div></li>`;
    }).join('')}</ul></details>`;
  }
  function detailContent(record,feedback){
    const id=record.id;
    const isOrder=record.record_kind==='order'||currentOrders().some(p=>p.id===id),historical=!isOrder&&L.historicalPending(record);
    const events=L.timelineEntries(record.events),orderEvents=L.timelineEntries(record.order_events),assessment=L.pickupSourceAssessment(record,state.accounts);
    const latest=isOrder?orderEvents[0]:L.currentTransportEvent(record);
    const sourceCount=(record.sources||[]).length,hasCainiao=!isOrder&&(record.sources||[]).some(s=>s.provider==='cainiao'),hasTrace=!isOrder&&(record.trace_available===true||record.trace_available===undefined&&record.query_suspended!==true&&hasCainiao),attention=!isOrder&&L.pickupAttention(record);
    const traceSources=(Array.isArray(record.trace_sources)?record.trace_sources:[]).filter(s=>s&&typeof s==='object');
    const onlyCabinet=!isOrder&&sourceCount>0&&(record.sources||[]).every(source=>source.provider==='fengchao')&&!traceSources.length&&!events.some(event=>event.sources.some(source=>source.provider&&source.provider!=='fengchao'));
    const eventOrder=events.length?(events.every(event=>L.transportTimeMillis(event.time)!==null)?'按物流时间倒序':'按来源顺序展示 · 部分节点时间未完整提供'):'等待来源返回实际事件';
    const empty=isOrder?'来源平台尚未返回真实运单号，暂不能据此判断是否已发货或已取件。':record.tracking_number?'已取得运单号，但来源暂未返回运输轨迹。缺失阶段不会补写成已发生。':'来源暂未返回详细运输轨迹；到站与取件信息以当前平台记录为准。';
    return {title:isOrder?'订单待物流':'包裹详情',hasTrace,html:`
      <p id="detail-record-notice" class="hint${record.absent?'':' hidden'}" role="status">${record.absent?'此包裹本次来源列表未返回，保留上次记录；这不表示已经取走。':''}</p>
      <div class="detail-summary"><div class="parcel-badges"><span class="parcel-state" data-state="${esc(isOrder?'order':record.status)}">${isOrder?'订单信息':esc(['records_only','review'].includes(L.pickupAction(record).kind)?L.pickupAction(record).label:statusNames[record.status]||'状态待核对')}</span></div><h3>${esc(record.title||record.carrier||'来源记录')}</h3>
      <p class="detail-waybill">${isOrder?'订单号：'+esc(record.order_id||'平台未提供'):esc(record.carrier||'承运商待确认')+' '+esc(record.tracking_number||'运单号未返回')}</p>
      ${parcelIdentityMarkup(record)}${!isOrder&&L.locationName(record)?`<p class="detail-location">${esc(L.locationName(record))}</p>`:''}
      ${historical?'<p class="banner">历史待核对：最新有效物流时间已超过 30 天。平台仍返回待取，旧取件码是否可用需到平台核对。</p>':''}
      ${!isOrder&&(L.displayPickupCode(record)||attention)?`<div class="detail-pickup-panel pickup-panel${attention?' pickup-retained':''}${historical?' pickup-historical':''}">${attention?`<div class="pickup-attention" role="status"><span aria-hidden="true">!</span>${esc(attention.label)}</div>`:''}<span class="pickup-label">${L.pickupAction(record).kind==='records_only'?'历史取件码':L.pickupAction(record).kind==='review'?'上次取件码 · 当前状态待核对':record.query_suspended===true?'来源已停用 · 上次取件码':historical?'平台历史取件码 · 待核对':record.pickup_code_needs_review?'最后有效码 · 待核对':'取件码'}</span>${L.displayPickupCode(record)?`<p class="pickup-code detail-pickup">${esc(record.pickup_code)}</p>`:'<strong class="pickup-empty">暂无取件码</strong>'}${lockerClockMarkup(record,true)}${L.locationName(record)?`<div class="pickup-place">${esc(L.locationName(record))}</div>`:''}</div>`:''}
      ${record.query_suspended===true&&L.pickupAction(record).kind!=='records_only'?'<p class="history-only-banner">来源已停用，显示上次物流；待启用账号核对。不会自动补查已停用来源。</p>':''}
      ${record.status_raw?`<p class="detail-platform-status">来源返回状态：${esc(record.status_raw)}</p>`:''}
      <p class="query-time">来源账号查询：${esc(L.timestampText(record.seen_at,'暂无来源账号查询时间'))}</p>
      ${!isOrder?pickupVerificationMarkup(record,true):''}
      ${isOrder?`<div class="detail-latest"><p class="parcel-latest">${esc(latest?.text||'来源暂未返回订单流程事件')}</p><div class="event-time">订单流程时间：<time>${esc(L.timestampText(latest?.time))}</time></div></div>`:''}
      ${!isOrder&&record.manual_collected?'<p class="info-note">你已手工标记取走；下方保留平台返回的实际事件。</p>':''}
      ${L.pickupAction(record).kind!=='records_only'&&record.needs_review&&(record.status!=='collected'||record.status_conflict_message)?assessment.sourceOnly?'<div class="source-scope-note">当前取件码已核对；其他查询范围的列表覆盖见下方。</div>':`<div class="banner">${esc(record.status_conflict_message||'来源状态或同步结果需要核对，已有记录继续保留。')}</div>`:''}
      ${!isOrder&&(record.status!=='collected'||record.manual_collected)?`<div class="detail-manual-action"><button type="button" class="secondary" data-action="${record.manual_collected?'undo':'collected'}" data-id="${esc(record.id)}">${record.manual_collected?'撤销手工已取标记':'确认已取 · 手工标记'}</button><span class="hint">仅记录家庭取件确认，不更改平台状态。</span></div>`:''}</div>
      <div class="timeline-heading"><div><h3>${isOrder?'物流信息':'运输、到站与取件记录'}</h3><p class="muted">${isOrder?'取得真实运单后，会进入包裹清单。':`${eventOrder} · ${events.length} 条实际事件 · ${sourceCount} 个包裹查询来源${traceSources.length?' + '+traceSources.length+' 个补充轨迹来源':''}`}</p></div>${hasTrace?'<button id="trace-parcel" class="secondary">补查运输轨迹</button>':''}</div>
      ${onlyCabinet?'<p class="timeline-scope-note">丰巢提供入柜 / 取件记录，运输过程需补查。未取得的运输节点不会补造。</p>':''}
      <p id="trace-feedback" class="hint" role="status">${esc(feedback?.message||'')}</p><p id="trace-error" class="error" role="alert"></p>
      ${isOrder?`<p class="muted timeline-empty">${esc(empty)}</p>`:transportStageMarkup(record,latest)+timelineMarkup(events,empty)}
      ${!isOrder?pickupSourcesMarkup(record):''}
      ${!isOrder?locationEvidenceMarkup(record):''}
      <details class="order-flow" data-detail-key="order-flow"><summary>下单与仓库流程 <span>${orderEvents.length} 条订单事件</span></summary>${orderEvents.length?`<div class="order-latest"><p class="parcel-latest">${esc(orderEvents[0].text)}</p><div class="event-time">订单流程时间：<time>${esc(L.timestampText(orderEvents[0].time))}</time></div></div>`:''}<p class="hint">订单流程单独列出，不代表物流签收或家人已取走。</p>${timelineMarkup(orderEvents,'来源暂未返回下单与仓库流程。','订单流程时间')}</details>
      <details class="source-evidence" data-detail-key="package-sources"><summary>包裹查询来源 <span>${sourceCount} 个来源 · 查看各来源账号查询时间</span></summary><ul class="source-list">${sourcesMarkup(record)}</ul></details>
      ${assessment.accountIds.length?`<details class="source-evidence" data-detail-key="account-health"><summary>来源账号查询情况 <span>${assessment.accountIds.length} 个账号</span></summary>${assessment.accountIds.map(id=>accountHealthMarkup(state.accounts.find(account=>account.id===id),true)).join('')}</details>`:''}
      ${traceSources.length?`<details class="source-evidence trace-evidence" data-detail-key="trace-sources"><summary>补充运输轨迹 <span>${traceSources.length} 个来源 · 不代表平台包裹覆盖</span></summary><ul class="source-list">${traceSources.map(source=>`<li><strong>${esc(sourceLabel(source))}</strong><span class="query-time">补查时间：${esc(L.timestampText(source.fetched_at,'平台未提供补查时间'))}${Number.isInteger(source.event_count)&&source.event_count>=0?' · '+source.event_count+' 条实际事件':''}</span></li>`).join('')}</ul></details>`:''}
    `};
  }
  let activeDetailView=null;
  function detail(id,feedback){
    const record=state.parcels.find(p=>p.id===id)||currentOrders().find(p=>p.id===id);if(!record)return;
    const content=detailContent(record,feedback);modal(content.title,content.html,{wide:true});
    const view={active:true,busy:false,id,feedback,lastHtml:content.html,hasTrace:content.hasTrace,missing:false};
    activeDetailView=view;
    modalCleanup=()=>{view.active=false;if(activeDetailView===view)activeDetailView=null;};
    async function requestTrace(){
      if(!view.active||view.busy||view.missing||!view.hasTrace||!byId('modal').open)return;
      view.busy=true;
      const startingRecord=state.parcels.find(p=>p.id===id);
      const button=byId('trace-parcel');button.disabled=true;button.textContent='正在补查…';byId('trace-error').textContent='';
      try{
        const result=await api(`/api/parcels/${encodeURIComponent(id)}/trace`,{});
        if(!view.active||!byId('modal').open)return;
        if(!result.parcel||result.parcel.id!==id)throw new Error('补查接口未返回有效包裹，原有时间线已保留。');
        const index=state.parcels.findIndex(p=>p.id===id),unchanged=index>=0&&state.parcels[index]===startingRecord;
        // A list received while this trace was in flight owns the current
        // entity state. The next ordinary list read can carry the saved extra
        // trace; a late trace response must not restore an old pickup code.
        if(unchanged)state.parcels[index]=result.parcel;
        const warnings=Array.isArray(result.warnings)?result.warnings.filter(w=>typeof w==='string'):[];
        view.feedback={message:[unchanged?result.message||(result.cached?'已读取最近补查的轨迹。':'补查完成，已保留平台实际返回的事件。'):'补查已返回；保留较新的清单状态，新增轨迹随清单更新。',...warnings].join(' ')};
        view.busy=false;refreshOpenDetail(true);
      }catch(error){
        if(view.active&&byId('modal').open){
          const retryLater=error.status===429||error.status===409;
          byId('trace-error').textContent=`${retryLater?'暂未补查':'补查未完成'}：${error.message} 原有时间线继续保留。${retryLater?'稍后可手动补查。':''}`;
          button.disabled=false;button.textContent='补查运输轨迹';
        }
      }finally{
        if(view.active){view.busy=false;refreshOpenDetail();}
      }
    }
    view.requestTrace=requestTrace;
    if(content.hasTrace)byId('trace-parcel').onclick=requestTrace;
  }
  function refreshOpenDetail(force=false){
    const view=activeDetailView;if(!view?.active||view.busy||!byId('modal').open)return false;
    const record=state.parcels.find(p=>p.id===view.id)||currentOrders().find(p=>p.id===view.id);
    if(!record){
      view.missing=true;
      const notice=byId('detail-record-notice');notice.textContent='本次清单暂未返回此记录，保留已打开的信息；这不表示已经取走。';notice.classList.remove('hidden');
      if(view.hasTrace)byId('trace-parcel').disabled=true;
      return false;
    }
    const content=detailContent(record,view.feedback);
    if(!force&&!view.missing&&content.html===view.lastHtml)return false;
    const body=byId('modal-content'),scroll=body.scrollTop||0;
    const expansion=new Map([...body.querySelectorAll('details[data-detail-key]')].map(node=>[node.dataset.detailKey,node.open]));
    const active=document.activeElement,inside=active&&body.contains?.(active);
    const focusedId=inside?active.id:'',focusedSection=inside&&active.tagName==='SUMMARY'?active.closest('details[data-detail-key]')?.dataset.detailKey:'';
    const errorText=byId('trace-error').textContent;
    body.innerHTML=content.html;view.lastHtml=content.html;view.hasTrace=content.hasTrace;view.missing=false;
    setModalTitle(byId('modal-title'),content.title);
    for(const node of body.querySelectorAll('details[data-detail-key]'))if(expansion.has(node.dataset.detailKey))node.open=expansion.get(node.dataset.detailKey);
    if(content.hasTrace)byId('trace-parcel').onclick=view.requestTrace;
    byId('trace-error').textContent=errorText;refreshPhoneVisibility();
    if(focusedId){const node=document.getElementById(focusedId);if(node&&body.contains?.(node))node.focus({preventScroll:true});}
    else if(focusedSection){const node=[...body.querySelectorAll('details[data-detail-key]')].find(node=>node.dataset.detailKey===focusedSection);node?.querySelector('summary')?.focus({preventScroll:true});}
    body.scrollTop=scroll;
    return true;
  }
  function renderOrders(){
    byId('filters').querySelectorAll('button').forEach(b=>b.classList.toggle('selected',b.dataset.filter==='orders'));
    const search=byId('search').value.trim().toLowerCase(),owner=byId('owner-filter').value,phoneId=byId('phone-filter').value;
    const orders=currentOrders().filter(p=>(!owner||p.owner===owner)&&L.matchesPickupFilters(p,{phoneId})&&(!search||[p.order_id,p.title,p.owner,p.status_raw].join(' ').toLowerCase().includes(search)));
    filterSummary(orders.length,true);
    const host=byId('parcel-list');
    const note='<div class="info-note">这里是尚未取得真实运单号的订单，不计入待取、在途或已取包裹。订单完成不代表家人已经取件。</div>';
    if(!orders.length){host.innerHTML=note+'<div class="empty"><h3>暂无符合筛选条件的订单</h3><p>平台返回真实运单后，会进入包裹清单；可以切换筛选或稍后联网刷新。</p></div>';return;}
    host.innerHTML=note+`<div class="station-group"><h2 class="station-title">订单待物流 <small>${orders.length} 条</small></h2>${orders.map(p=>{
      const latest=L.timelineEntries(p.order_events)[0],providers=[...new Set((p.sources||[]).map(s=>s.provider).filter(Boolean))];
      const pills=providers.map(provider=>`<span class="pill ${Object.hasOwn(names,provider)?provider:''}">${esc(names[provider]||'来源平台')}</span>`).join('');
      return `<article class="parcel-card order-card"><div><div class="parcel-top"><h3>${esc(p.title||'平台订单信息')}</h3>${pills}<span class="pill warning">未取得运单</span></div><div class="parcel-detail">${esc(p.owner||'归属待确认')}${p.phone||p.phone_full?' · '+phoneMarkup(p):''}<br>订单号 ${esc(p.order_id||'平台未提供')}</div><p class="parcel-latest">${esc(latest?.text||p.status_raw||'来源暂未返回订单流程信息')}${p.absent?' · 本次列表未返回，保留订单历史':''}</p><div class="event-time">订单流程时间：<time>${esc(L.timestampText(latest?.time))}</time></div><div class="query-time">来源账号查询：<time>${esc(L.timestampText(p.seen_at,'暂无来源账号查询时间'))}</time></div></div><div class="pickup-area"><span class="pill">订单信息</span><button class="text-button" data-action="detail" data-id="${esc(p.id)}">查看详情</button></div></article>`;
    }).join('')}</div>`;
  }
  const phoneSortModes={manual:'自定义',name_asc:'称呼',phone_asc:'手机号',pending_desc:'待取多的优先'};
  let phoneSortBusy=false,phoneSortRequested='';
  function phoneSorting(value=state.phone_sorting){
    return value&&Object.hasOwn(phoneSortModes,value.mode)&&Number.isSafeInteger(value.revision)&&value.revision>=0?value:null;
  }
  function renderPhoneSorting(){
    const select=byId('family-sort'),button=byId('family-order-edit'),sorting=phoneSorting();
    select.value=phoneSortBusy?phoneSortRequested:sorting?.mode||'manual';
    select.disabled=phoneSortBusy||!sorting;button.disabled=phoneSortBusy||!sorting||!currentPhones().length;
    select.title=sorting?'排序保存在 NAS，所有家人设备共享。':'等待服务提供排序设置。';
  }
  function applyPhoneSorting(result){
    const sorting=phoneSorting(result?.phone_sorting),phones=result?.phones;
    if(!sorting||!Array.isArray(phones)||phones.length>100||phones.some(phone=>!phone||typeof phone.id!=='string'||!phone.id||typeof phone.owner!=='string'||!L.canonicalPhone(phone.phone))||new Set(phones.map(phone=>phone.id)).size!==phones.length||!Array.isArray(sorting.manual_ids)||sorting.manual_ids.length!==phones.length||new Set(sorting.manual_ids).size!==phones.length||sorting.manual_ids.some(id=>!phones.some(phone=>phone.id===id)))throw new Error('号码排序结果暂时无法核对，请重新读取。');
    if(phoneSorting()?.revision>sorting.revision)return false;
    const previous=new Map((state.phones||[]).map(phone=>[phone.id,phone]));
    state.phones=phones.map(phone=>({...previous.get(phone.id),...phone,connections:phone.connections||previous.get(phone.id)?.connections||[]}));
    state.phone_sorting={...sorting,manual_ids:Array.isArray(sorting.manual_ids)?[...sorting.manual_ids]:[]};
    renderPhones();refreshPhoneVisibility();return true;
  }
  async function setPhoneSort(mode){
    const sorting=phoneSorting();if(phoneSortBusy||!sorting||!Object.hasOwn(phoneSortModes,mode))return;
    if(mode===sorting.mode){renderPhoneSorting();return;}
    phoneSortBusy=true;phoneSortRequested=mode;renderPhoneSorting();
    const origin={x:root.scrollX||0,y:root.scrollY||0,view:typeof currentView==='string'?currentView:''};
    try{const result=await api('/api/phones/order',{mode,revision:sorting.revision},'PUT');applyPhoneSorting(result);toast('家人排序已保存，所有设备共享。');}
    catch(error){if(error.status===409){let refreshed=false;try{applyPhoneSorting(await api('/api/phones/order',undefined,'GET'));refreshed=true;}catch{}toast(refreshed?'其他设备已更新排序，本次选择未覆盖。已读取最新顺序，请重新选择。':'其他设备已更新排序，本次选择未覆盖。请刷新后重新选择。');}else toast(error.message);}
    finally{phoneSortBusy=false;phoneSortRequested='';renderPhoneSorting();if(origin.view===currentView)root.scrollTo?.({left:origin.x,top:origin.y,behavior:'instant'});}
  }
  async function managePhoneOrder(){
    if(phoneSortBusy)return;
    const opening={active:true},controller=new AbortController(),origin={x:root.scrollX||0,y:root.scrollY||0,view:typeof currentView==='string'?currentView:''};
    const restore=()=>{if(origin.view===currentView)root.scrollTo?.({left:origin.x,top:origin.y,behavior:'instant'});};
    modal('调整家人顺序','<p class="muted" role="status">正在读取全家号码顺序…</p>');
    modalCleanup=()=>{opening.active=false;controller.abort();restore();};
    try{
      const fresh=await api('/api/phones/order',undefined,'GET',controller.signal);if(!opening.active||!byId('modal').open)return;
      applyPhoneSorting(fresh);
      const revision=phoneSorting().revision,phones=currentPhones(),draft=phones.map(phone=>phone.id),rows=new Map(phones.map(phone=>[phone.id,phone]));
      const view={active:true,busy:false,conflicted:false,pointer:null},request=new AbortController();
      modal('调整家人顺序',`<p class="phone-order-help">全部 ${phones.length} 位家人。拖动左侧手柄，或用上移、下移、置顶调整；保存后使用自定义顺序。</p><ol id="phone-order-list" class="phone-order-list" aria-label="全家号码顺序"></ol><p id="phone-order-status" class="hint" role="status" aria-live="polite">当前草稿，尚未保存。</p><p id="phone-order-error" class="error" role="alert"></p><div class="phone-order-actions"><button type="button" id="phone-order-save" class="primary">保存顺序</button><button type="button" id="phone-order-cancel" class="secondary">取消</button><button type="button" id="phone-order-reload" class="text-button hidden">读取最新顺序</button></div>`,{wide:true});
      const live=()=>view.active&&byId('modal').open,host=byId('phone-order-list');
      modalCleanup=()=>{view.active=false;view.pointer=null;request.abort();restore();};
      function move(id,to,focusAction=''){
        if(!live()||view.busy||view.conflicted)return;const from=draft.indexOf(id);if(from<0)return;
        to=Math.max(0,Math.min(draft.length-1,to));if(from===to)return;
        draft.splice(from,1);draft.splice(to,0,id);paint();
        byId('phone-order-status').textContent=`已将${rows.get(id).owner}移到第 ${to+1} 位，尚未保存。`;
        if(focusAction){const control=byId(`phone-order-${focusAction}-${to}`);(control.disabled?byId(`phone-order-grip-${to}`):control).focus({preventScroll:true});}
      }
      function targetAt(event){
        const row=document.elementFromPoint?.(event.clientX,event.clientY)?.closest?.('[data-phone-order-id]');
        return row&&host.contains?.(row)?row.dataset.phoneOrderId:'';
      }
      function clearDrag(){
        host.querySelectorAll('[data-phone-order-id]').forEach(row=>row.classList.remove('order-dragging','order-drop-target'));
      }
      function paint(){
        host.innerHTML=draft.map((id,index)=>{const phone=rows.get(id);return `<li data-phone-order-id="${esc(id)}" class="phone-order-row"><button type="button" id="phone-order-grip-${index}" class="phone-order-grip" draggable="true" aria-label="拖动${esc(phone.owner)}的顺序"><span aria-hidden="true">⠿</span></button><span class="phone-order-number">${index+1}</span><div class="phone-order-person"><strong>${esc(phone.owner)}</strong>${phoneMarkup(phone.phone)}</div><div class="phone-order-buttons"><button type="button" id="phone-order-up-${index}" aria-label="上移${esc(phone.owner)}" ${index===0?'disabled':''}>↑</button><button type="button" id="phone-order-down-${index}" aria-label="下移${esc(phone.owner)}" ${index===draft.length-1?'disabled':''}>↓</button><button type="button" id="phone-order-top-${index}" ${index===0?'disabled':''}>置顶</button></div></li>`;}).join('');
        draft.forEach((id,index)=>{
          byId(`phone-order-up-${index}`).onclick=()=>move(id,draft.indexOf(id)-1,'up');
          byId(`phone-order-down-${index}`).onclick=()=>move(id,draft.indexOf(id)+1,'down');
          byId(`phone-order-top-${index}`).onclick=()=>move(id,0,'top');
          const grip=byId(`phone-order-grip-${index}`);
          grip.ondragstart=event=>{if(view.busy||view.conflicted){event.preventDefault();return;}view.pointer={id,native:true};event.dataTransfer?.setData('text/plain',id);if(event.dataTransfer)event.dataTransfer.effectAllowed='move';};
          grip.ondragend=()=>{view.pointer=null;clearDrag();};
          grip.onpointerdown=event=>{if(event.pointerType==='mouse'||event.isPrimary===false||view.busy||view.conflicted)return;event.preventDefault();view.pointer={id,pointerId:event.pointerId,target:id};grip.setPointerCapture?.(event.pointerId);};
          grip.onpointermove=event=>{const pointer=view.pointer;if(!pointer||pointer.native||pointer.pointerId!==event.pointerId)return;const target=targetAt(event);if(target)pointer.target=target;clearDrag();host.querySelectorAll('[data-phone-order-id]').forEach(row=>{row.classList.toggle('order-dragging',row.dataset.phoneOrderId===id);row.classList.toggle('order-drop-target',row.dataset.phoneOrderId===pointer.target);});const rect=host.getBoundingClientRect();if(event.clientY<rect.top+32)host.scrollTop-=18;else if(event.clientY>rect.bottom-32)host.scrollTop+=18;};
          grip.onpointerup=event=>{const pointer=view.pointer;if(!pointer||pointer.native||pointer.pointerId!==event.pointerId)return;view.pointer=null;const target=targetAt(event)||pointer.target;clearDrag();move(id,draft.indexOf(target),'grip');};
          grip.onpointercancel=()=>{if(!view.pointer?.native){view.pointer=null;clearDrag();}};
        });refreshPhoneVisibility();
      }
      host.ondragover=event=>{if(!view.pointer?.native||view.busy||view.conflicted)return;event.preventDefault();if(event.dataTransfer)event.dataTransfer.dropEffect='move';};
      host.ondrop=event=>{if(!view.pointer?.native)return;event.preventDefault();const id=view.pointer.id,target=targetAt(event);view.pointer=null;clearDrag();if(target)move(id,draft.indexOf(target),'grip');};
      paint();
      byId('phone-order-cancel').onclick=closeModal;
      byId('phone-order-reload').onclick=()=>{if(live()&&!view.busy)return managePhoneOrder();};
      byId('phone-order-save').onclick=async()=>{
        if(!live()||view.busy||view.conflicted)return;view.busy=true;view.pointer=null;clearDrag();byId('phone-order-save').disabled=true;byId('phone-order-error').textContent='';
        try{const result=await api('/api/phones/order',{mode:'manual',revision,phone_ids:[...draft]},'PUT',request.signal);if(!live())return;applyPhoneSorting(result);closeModal();toast('自定义顺序已保存，所有设备共享。');}
        catch(error){if(live()){view.conflicted=error.status===409;byId('phone-order-error').textContent=view.conflicted?'其他设备已更新号码或顺序。本次草稿未覆盖最新设置；请读取最新顺序后再调整。':error.message;byId('phone-order-reload').classList.toggle('hidden',!view.conflicted);}}
        finally{if(live()){view.busy=false;byId('phone-order-save').disabled=view.conflicted;}}
      };
    }catch(error){if(opening.active&&byId('modal').open){modal('暂未读取家人顺序',`<p class="error">${esc(error.message)}</p><button type="button" id="phone-order-start-retry" class="secondary">重新读取</button>`);modalCleanup=()=>restore();byId('phone-order-start-retry').onclick=managePhoneOrder;}}
  }
  function renderPhones(){
    renderPhoneSorting();
    const phones=currentPhones(),host=byId('phone-list'),plan=L.familyQueue(phones),button=byId('connect-family');
    const queryButton=byId('family-query-accounts');if(queryButton)queryButton.textContent=`查询账号 · ${L.activeAccounts(state.accounts).length}`;
    const filtered=L.filterFamilyByConnection(phones,state.accounts,familyMode,byId('family-search').value);byId('family-visible-count').textContent=`显示 ${filtered.length} / ${phones.length} 个号码`;
    for(const mode of ['all','connected','attention']){const node=byId('family-mode-'+mode);node.classList.toggle('selected',familyMode===mode);node.setAttribute('aria-pressed',String(familyMode===mode));}
    button.disabled=!plan.queue.length;button.textContent=phones.length?(plan.queue.length?`继续验证剩余 ${plan.queue.length} 个`:'全部号码已授权'):'连续连接丰巢';
    if(!phones.length){host.innerHTML='<div class="empty"><h3>登记全家的收件号码</h3><p>批量粘贴称呼和完整手机号后，在每位家人卡片内连接平台。已有账号仍保留在下方未归属区域。</p><button class="primary" data-action="import-phones">批量导入号码</button></div>';return;}
    const providers=L.availableFamilyProviders(state);
    byId('family-fc-summary').textContent=`丰巢已授权 ${plan.skipped} / ${plan.total} · 待登录 ${plan.queue.length}`;
    host.innerHTML=(!filtered.length?'<div class="family-search-empty">没有找到匹配号码。<button type="button" class="text-button" data-action="clear-family-search">清除查找</button></div>':'')+filtered.map(phone=>{
      const linked=L.activeAccounts(L.accountsForPhone(phone,state.accounts)),summary=L.phoneParcelSummary(phone,state.parcels,state.accounts);
      const visibleProviders=providers.filter(provider=>provider==='fengchao'||linked.some(account=>account.provider===provider));
      const slots=visibleProviders.map(provider=>{
        const group=linked.filter(account=>account.provider===provider),legacy=provider==='fengchao'?L.chooseConnection(phone):null;
        const available=(state.providers||[]).includes(provider),entry=group.length===1?group[0]:!group.length&&legacy?legacy:null;
        const providerName=names[provider]||provider,providerClass=Object.hasOwn(names,provider)?provider:'';
        const rank={expired:4,verification:3,unconfirmed:2,unconnected:1,authenticated:0},health=group.length>1?group.map(L.accountState).sort((a,b)=>rank[b.kind]-rank[a.kind])[0]:L.accountState(entry),label=!available&&!group.length?'尚未启用':group.length>1?`${group.filter(L.loggedIn).length}/${group.length} 已登录`:health.label;
        const action=provider==='fengchao'&&!group.length&&!L.authorized(legacy)?'phone-connect':'phone-platform';
        return `<div class="family-platform-slot"><button type="button" class="family-platform-button ${health.tone}" data-login="${esc(health.kind)}" data-action="${action}" data-phone-id="${esc(phone.id)}" data-provider="${esc(provider)}" ${!available&&!group.length?'disabled':''} ${phoneAria(phone.phone,'','，'+providerName+'，'+label)}><span class="pill ${providerClass}">${esc(providerName)}</span><span>${esc(label)}</span></button>${group.length>1?`<ul class="family-platform-accounts">${group.map(account=>`<li><span>${phoneTextMarkup(account.label)}</span><button type="button" class="text-button" data-action="manage-family-account" data-id="${esc(account.id)}">${esc(L.accountState(account).label)}</button></li>`).join('')}</ul>`:''}</div>`;
      }).join('');
      const failures=providers.map(provider=>{const group=linked.filter(account=>account.provider===provider),label=L.familyQueryLabel(group);return label?`<button type="button" class="family-query-problem" data-action="family-query-problems" data-phone-id="${esc(phone.id)}" data-provider="${esc(provider)}"><span>${esc(names[provider]||provider)} · ${esc(label)}</span><span aria-hidden="true">›</span></button>`:'';}).join('');
      const sharedNote=!linked.some(account=>account.provider!=='fengchao')?'<p class="family-shared-query-note">家人号码用于收件归类，查询账号在上方统一管理。</p>':'';
      const unassignedSummary=[summary.unconfirmedPending?`${summary.unconfirmedPending} 件有取件码`:'',summary.unlinkedReceiptUncertain?`${summary.unlinkedReceiptUncertain} 件取走未确认`:''].filter(Boolean).join(' · ');
      return `<article class="account-card phone-card${failures?' has-query-issue':''}"><div class="family-person-heading">${familyIdentityMarkup(phone)}<button type="button" class="text-button" data-action="edit-family-phone" data-phone-id="${esc(phone.id)}">编辑</button></div>${familyNoteMarkup(phone.note)}<div class="family-card-summary"><div class="family-parcel-stats"><button type="button" data-action="family-show-parcels" data-phone-id="${esc(phone.id)}" data-status="pending" ${phoneAria(phone.phone,'查看',`的 ${summary.pending} 件明确归属待取包裹`)}><span>本号待取</span><strong>${summary.pending}</strong>${summary.historicalPending?`<small>其中 ${summary.historicalPending} 件历史待核对</small>`:''}</button>${summary.inTransit?`<button type="button" data-action="family-show-parcels" data-phone-id="${esc(phone.id)}" data-status="in_transit" ${phoneAria(phone.phone,'查看',`的 ${summary.inTransit} 件在途包裹`)}><span>正在路上</span><strong>${summary.inTransit}</strong></button>`:''}${summary.receiptUncertainPending?`<button type="button" data-action="family-show-parcels" data-phone-id="${esc(phone.id)}" data-status="pending"><span>取走未确认</span><strong>${summary.receiptUncertainPending}</strong></button>`:''}</div><button type="button" class="text-button family-platform-total family-card-manage" data-action="manage-family-phone" data-phone-id="${esc(phone.id)}" aria-label="账号管理，此号码有 ${linked.length} 个启用查询账号" title="账号管理">查询账号 ${linked.length} ›</button></div>${summary.conflictedPending?`<p class="family-assignment-issue">${summary.conflictedPending} 条记录的收件归属需核对。</p>`:''}${unassignedSummary?`<details class="family-unconfirmed"><summary>收件归属待确认 · ${esc(unassignedSummary)}</summary><p>这些记录已保留，暂未计入本号；查到收件号码后自动归类。</p></details>`:''}${slots?`<div class="family-platform-grid">${slots}</div>`:''}${sharedNote}${failures?`<div class="family-query-problems" aria-label="平台查询问题">${failures}</div>`:''}</article>`;
    }).join('');
  }
  function accountPhoneCaption(account){
    const phone=currentPhones().find(phone=>phone.id===account.phone_id);
    return phone?.phone||L.canonicalPhone(account.phone_full||account.phone)||account.phone||'未归属号码';
  }
  let activeLoginContext=null,loginSequence=0;
  function loginContext(account,phone){
    const family=phone||currentPhones().find(item=>item.id===account.phone_id),target=Object.freeze({accountId:String(account.id||''),provider:String(account.provider||'fengchao'),phoneId:String(family?.id||account.phone_id||''),owner:String(family?.owner||account.owner||account.label||'未归属家人'),phone:L.canonicalPhone(family?.phone||account.phone_full||account.phone)});
    const context={sequence:++loginSequence,target,origin:{view:typeof currentView==='string'?currentView:'family',search:byId('family-search').value,mode:familyMode,x:Number(root.scrollX)||0,y:Number(root.scrollY)||0}};
    activeLoginContext=context;return context;
  }
  function loginTitle(context){const target=context.target;return `${target.owner} · ${target.phone||'目标号码待填写'} · ${names[target.provider]||target.provider}`;}
  function loginModal(context,stage,content,options={}){
    modal(loginTitle(context),`<p class="login-stage">${esc(stage)}</p>${content}`,options);
    byId('modal').classList.add('login-context-modal');
    // A login target must remain unambiguous even when the general phone-eye
    // preference hides numbers elsewhere. It is not a reported platform phone.
    byId('modal-title').textContent='本次目标：'+loginTitle(context);
  }
  function loginCleanup(clean){return ()=>{clean();byId('modal').classList.remove('login-context-modal');};}
  function restoreLoginOrigin(context){
    if(activeLoginContext!==context)return;
    if(typeof currentView==='string'&&currentView!==context.origin.view)return;
    if(context.origin.view==='family'){byId('family-search').value=context.origin.search;familyMode=context.origin.mode;renderPhones();}
    root.scrollTo?.({left:context.origin.x,top:context.origin.y,behavior:'instant'});
  }
  async function refreshLoginDashboard(context,live,signal){
    if(activeLoginContext!==context||!live())return;
    const sequence=root.beginDashboardRead?.();
    try{const snapshot=await api('/api/dashboard',undefined,'GET',signal);if(activeLoginContext!==context||!live()||signal?.aborted)return;
      if(!snapshot||!Array.isArray(snapshot.accounts)||!Array.isArray(snapshot.phones)||!Array.isArray(snapshot.parcels))return;
      if(root.applyDashboardSnapshot)root.applyDashboardSnapshot(snapshot,sequence);else{state=snapshot;render();}restoreLoginOrigin(context);
    }catch{/* A successful authorization stays visible if the background read fails. */}
  }
  function loginIdentity(value){
    const source=value?.login_identity;
    if(!source||!['matched','masked_consistent','unverified','mismatch','confirmed'].includes(source.status))return {status:'unverified',reported_phone:'',account_name:'',target_phone:'',can_move:false};
    const safe=(key,limit)=>typeof source[key]==='string'?source[key].trim().slice(0,limit):'';
    return {status:source.status,target_phone:L.canonicalPhone(source.target_phone),reported_phone:safe('reported_phone',40),account_name:safe('account_name',100),message:safe('message',300),can_move:source.can_move===true,suggested_phone_id:safe('suggested_phone_id',100),suggested_owner:safe('suggested_owner',50),suggested_phone:L.canonicalPhone(source.suggested_phone)};
  }
  function assertLoginResult(context,result,moved=false,selectedPhone=''){
    const target=context.target,identity=loginIdentity(result);
    if(!result||result.provider&&result.provider!==target.provider||result.source_account_id&&target.accountId&&result.source_account_id!==target.accountId||!moved&&result.account_id&&target.accountId&&result.account_id!==target.accountId)throw new Error('返回的登录账号与本次目标不一致，请保留页面核对。');
    const expected=moved?selectedPhone:target.phone;
    if(identity.target_phone&&expected&&identity.target_phone!==L.canonicalPhone(expected))throw new Error('返回的绑定号码与本次选择不一致，请保留页面核对。');
    if(!moved&&result.status==='confirmed'&&expected&&L.canonicalPhone(identity.reported_phone)&&L.canonicalPhone(identity.reported_phone)!==L.canonicalPhone(expected))throw new Error('平台返回的完整号码与目标不一致，本次结果需要人工核对。');
    if(moved&&(result.status!=='confirmed'||typeof result.account_id!=='string'||!result.account_id))throw new Error('尚未取得本次账号绑定的确认结果，请核对后重试。');
  }
  function identityMarkup(identity){
    const reported=identity.reported_phone||'平台未提供可核对的手机号';
    const explanation=identity.status==='matched'?'平台返回号码与本次目标一致。':identity.status==='confirmed'?'绑定已按本次本人确认保存。':identity.status==='masked_consistent'?'脱敏号码与目标相符，但不足以独立确认完整号码。':identity.status==='mismatch'?'平台返回号码与原目标不一致，请选择实际账号对应的家人卡。':'尚未取得完整手机号证据，请在官方页面核对实际账号后再选择绑定。';
    return `<section class="login-identity-evidence" data-state="${identity.status}"><h3>核对实际登录账号</h3><dl><div><dt>平台手机号</dt><dd>${esc(reported)}</dd></div>${identity.account_name?`<div><dt>平台账号</dt><dd>${esc(identity.account_name)}</dd></div>`:''}</dl><p>${esc(explanation)}</p></section>`;
  }
  function identityPhoneFits(identity,phone){
    const candidate=L.canonicalPhone(phone),reported=L.canonicalPhone(identity.reported_phone);if(!candidate)return false;if(reported)return candidate===reported;
    // Visible masked digits can reject a contradiction; they never select or
    // recommend a card, nor prove the hidden digits of a phone number.
    const mask=identity.reported_phone;return !/^[0-9*]{11}$/.test(mask)||!mask.includes('*')||[...mask].every((digit,index)=>digit==='*'||digit===candidate[index]);
  }
  function completedLogin(context,result,next){
    if(activeLoginContext!==context)return;
    const identity=loginIdentity(result),view={active:true},controller=new AbortController();
    loginModal(context,'登录结果',`<div class="workflow-result"><span class="success-symbol">✓</span><h3>授权已保存</h3>${identityMarkup(identity)}${identity.target_phone?`<p class="login-saved-target">已保存到家人号码：<strong>${esc(identity.target_phone)}</strong></p>`:''}<p class="hint">请核对上方原目标和实际平台账号。查询结果另看查询记录；关闭后保留原家人列表位置。</p><button id="login-complete-close" class="primary wide">已核对，关闭</button>${next?'<button id="login-next-person" class="secondary wide">核对完成，继续下一个号码</button>':''}</div>`);
    const live=()=>view.active&&activeLoginContext===context&&byId('modal').open;
    modalCleanup=loginCleanup(()=>{view.active=false;controller.abort();restoreLoginOrigin(context);});
    byId('login-complete-close').onclick=()=>{if(!live())return;closeModal();};
    if(next)byId('login-next-person').onclick=()=>{if(live())next();};
    refreshLoginDashboard(context,live,controller.signal);
  }
  function reviewLoginIdentity(context,result,challengeId,next){
    if(activeLoginContext!==context)return;
    const identity=loginIdentity(result),target=context.target,view={active:true,busy:false},controller=new AbortController();
    const reportedFull=L.canonicalPhone(identity.reported_phone),phones=currentPhones(),suggested=identity.can_move&&reportedFull&&phones.find(phone=>phone.id===identity.suggested_phone_id&&L.canonicalPhone(phone.phone)===identity.suggested_phone&&L.canonicalPhone(phone.phone)===reportedFull);
    const current=phones.find(phone=>phone.id===target.phoneId),canCurrent=!!current&&identity.status!=='mismatch'&&identityPhoneFits(identity,current.phone);
    loginModal(context,'保存前核对',`${identityMarkup(identity)}<p class="hint">此时尚未保存这次候选授权。选择正确的家人号码后，由你确认绑定。</p><label class="login-identity-ack"><input id="login-identity-ack" type="checkbox">我已在官方页面核对实际账号，确认所选家人号码正确</label>${canCurrent?`<button id="login-identity-current" class="primary wide">确认绑定当前号码 ${esc(current.phone)}</button>`:''}${suggested?`<button id="login-identity-move" class="secondary wide">移到 ${esc(suggested.owner)} · ${esc(suggested.phone)}</button>`:''}<label>选择其他家人号码<select id="login-identity-phone"><option value="">请选择正确号码</option>${phones.map(phone=>`<option value="${esc(phone.id)}" ${identityPhoneFits(identity,phone.phone)?'':'disabled'}>${esc(phone.owner)} · ${esc(phone.phone)}</option>`).join('')}</select></label><button id="login-identity-other" class="secondary wide">确认绑定所选号码</button><p id="login-identity-error" class="error" role="alert"></p><button id="login-identity-cancel" class="text-button wide">暂不保存，关闭</button>`,{wide:true});
    const live=()=>view.active&&activeLoginContext===context&&byId('modal').open;
    modalCleanup=loginCleanup(()=>{view.active=false;controller.abort();restoreLoginOrigin(context);});
    async function confirm(phoneId){
      if(!live()||view.busy)return;const phone=phones.find(item=>item.id===phoneId),error=byId('login-identity-error');
      if(!phone){error.textContent='请选择已登记的正确家人号码。';return;}
      if(!identityPhoneFits(identity,phone.phone)){error.textContent='平台返回号码的可见数字不一致，不能绑定到这个号码。';return;}
      if(!byId('login-identity-ack').checked){error.textContent='请先在官方页面核对账号，并勾选确认。';return;}
      const buttonIds=['login-identity-other',...canCurrent?['login-identity-current']:[],...suggested?['login-identity-move']:[]];
      view.busy=true;error.textContent='';for(const id of buttonIds)byId(id).disabled=true;
      try{const saved=await api(`/api/auth/${encodeURIComponent(challengeId)}/confirm-identity`,{phone_id:phoneId,acknowledge_unverified:identity.status!=='matched'},undefined,controller.signal);if(!live())return;
        assertLoginResult(context,saved,true,phone.phone);completedLogin(context,saved,next);
      }catch(failure){if(live())error.textContent=failure.message;}
      finally{if(live()){view.busy=false;for(const id of buttonIds)byId(id).disabled=false;}}
    }
    if(canCurrent)byId('login-identity-current').onclick=()=>confirm(current.id);if(suggested)byId('login-identity-move').onclick=()=>confirm(suggested.id);byId('login-identity-other').onclick=()=>confirm(byId('login-identity-phone').value);byId('login-identity-cancel').onclick=closeModal;
  }
  function accountPhoneMarkup(account){const caption=accountPhoneCaption(account);return caption==='未归属号码'?esc(caption):phoneMarkup({phone:account.phone||caption,phone_full:L.canonicalPhone(caption),phone_display_kind:'account'});}
  function savedLoginIdentityMarkup(account){
    const identity=loginIdentity({login_identity:account.login_identity}),reported=identity.reported_phone,name=identity.account_name;
    const userConfirmed=identity.status==='confirmed'&&!!identity.target_phone;
    // Every public account has a default target, even when no platform identity
    // was observed. A family assignment alone must not create an evidence box.
    if(!reported&&!name&&!userConfirmed)return '';
    const number=value=>phoneMarkup({phone:value,phone_full:L.canonicalPhone(value),phone_display_kind:L.canonicalPhone(value)?'account':'platform'});
    const note=identity.status==='mismatch'?'平台号码与当前登记归属不一致，请在登录时重新核对。':userConfirmed?'此项为本人确认记录，不是平台返回手机号的证明。':reported&&!L.canonicalPhone(reported)?'平台只返回脱敏号码，不能独立核实完整手机号。':!reported?'昵称或账号尾号不能证明平台绑定的手机号。':'';
    return `<details class="family-account-secondary saved-login-identity"><summary>已保存账号身份</summary><div class="login-identity-evidence">${reported?`<p>平台返回号码：${number(reported)}</p>`:''}${name?`<p>平台账号：${esc(name)}</p>`:''}${userConfirmed?`<p>本人确认归属：${number(identity.target_phone)}</p>`:''}${note?`<p class="hint">${esc(note)}</p>`:''}</div></details>`;
  }
  function accountMarkup(account,showIdentity=false){
    const health=L.accountState(account),id=esc(account.id),connected=L.authorized(account);
    if(!L.enabled(account))return `<article class="family-account-entry paused-account-entry"><div class="family-account-heading"><span class="pill ${Object.hasOwn(names,account.provider)?account.provider:''}">${esc(names[account.provider]||account.provider)}</span><strong>${phoneTextMarkup(account.label||'未命名账号')}</strong><span class="connection-state idle">已停用</span></div><p class="muted">${accountPhoneMarkup(account)} · 保存的登录状态：${esc(health.label)}</p><p class="hint">不参与自动查询；原授权与历史记录保留。</p><div class="account-actions"><button type="button" class="secondary" data-action="toggle" data-id="${id}">恢复查询</button><button type="button" class="text-button" data-action="account-history" data-id="${id}">查看历史记录</button><button type="button" class="text-button" data-action="account-query-record" data-id="${id}">查询记录</button></div>${showIdentity?savedLoginIdentityMarkup(account):''}</article>`;
    return `<article class="family-account-entry"><div class="family-account-heading"><span class="pill ${Object.hasOwn(names,account.provider)?account.provider:''}">${esc(names[account.provider]||account.provider)}</span><strong>${phoneTextMarkup(account.label||'未命名账号')}</strong><span class="connection-state ${health.tone}">${esc(health.label)}</span></div><p class="muted">${phoneTextMarkup(account.owner||'未填写称呼')} · ${accountPhoneMarkup(account)}</p><div class="account-actions"><button type="button" class="${connected?'secondary':'primary'}" data-action="connect" data-id="${id}">${health.kind==='expired'?'重新登录':health.kind==='verification'?'完成验证':connected?'更换登录':'登录账号'}</button><button type="button" class="secondary" data-action="sync-account" data-id="${id}" ${!connected||!L.enabled(account)?'disabled':''}>查询</button>${account.provider==='pdd'?'':`<button type="button" class="secondary" data-action="import" data-id="${id}">导入会话</button>`}<button type="button" class="text-button" data-action="toggle" data-id="${id}">${L.enabled(account)?'暂停':'启用'}</button><button type="button" class="text-button" data-action="account-query-record" data-id="${id}">查询记录</button></div>${showIdentity?savedLoginIdentityMarkup(account):''}<details class="family-account-secondary"><summary>调整账号归属</summary><button type="button" class="text-button" data-action="assign-family-account" data-id="${id}">${account.phone_id?'修改所属号码':'选择所属号码'}</button></details></article>`;
  }
  function queryAccountRows(accounts){return accounts.map(account=>{const health=L.loginState(account);return `<article class="query-account-row${L.enabled(account)?'':' paused-account-row'}"><span class="pill ${Object.hasOwn(names,account.provider)?account.provider:''}">${esc(names[account.provider]||account.provider)}</span><div class="query-account-who"><strong>${phoneTextMarkup(account.label||account.owner||'平台账号')}</strong><span>${accountPhoneMarkup(account)}</span></div><span class="connection-state ${L.enabled(account)?health.tone:'idle'}">${L.enabled(account)?esc(health.label):'已停用'}</span><button type="button" class="text-button" data-action="manage-family-account" data-id="${esc(account.id)}">管理</button></article>`;}).join('');}
  function accountGroupsMarkup(accounts,showIdentity=false){const active=L.activeAccounts(accounts),paused=L.pausedAccounts(accounts);return (active.length?active.map(account=>accountMarkup(account,showIdentity)).join(''):'<p class="muted">此号码没有独立启用的查询账号，包裹仍按平台返回的收件信息归类。</p>')+(paused.length?`<details class="paused-query-accounts"><summary>已停用账号 <strong>${paused.length}</strong></summary><p class="hint">这些账号不再自动查询，历史与授权保留；需要时可在管理中恢复。</p>${queryAccountRows(paused)}</details>`:'');}
  function manageQueryAccounts(){const active=L.activeAccounts(state.accounts),paused=L.pausedAccounts(state.accounts);modal('家庭查询账号',`<div class="query-account-summary"><span>启用 <strong>${active.length}</strong></span><span>已停用 <strong>${paused.length}</strong></span></div><p class="hint">仅启用账号参与查询，家人号码仍用于归类包裹。</p><details class="query-coverage-scope"><summary>覆盖范围与查询来源</summary><p>${esc(L.queryCoverageText(state.accounts))}</p><p class="hint">登录状态只表示该账号授权状态，不表示已覆盖家人的全部包裹。</p></details><div class="query-account-list">${active.length?queryAccountRows(active):'<p class="muted">目前没有启用的查询账号。</p>'}</div>${paused.length?`<details class="paused-query-accounts"><summary>已停用账号 <strong>${paused.length}</strong></summary><p class="hint">原授权和历史保留。恢复查询会增加自动查询账号。</p>${queryAccountRows(paused)}</details>`:''}`,{wide:true});}
  async function showAccountHistory(accountId){
    const account=(state.accounts||[]).find(item=>item.id===accountId);if(!account)return;const view={active:true},controller=new AbortController();
    modal('历史记录 · '+(names[account.provider]||account.provider),'<p class="muted" role="status">正在读取已保存历史…</p>',{wide:true});modalCleanup=()=>{view.active=false;controller.abort();};
    try{const result=await api(`/api/accounts/${encodeURIComponent(accountId)}/history`,undefined,'GET',controller.signal);if(!view.active||!byId('modal').open)return;
      if(result?.history_only!==true||result.account_id!==accountId||!Array.isArray(result.parcels)||!Array.isArray(result.orders))throw new Error('历史记录格式暂不能识别，当前清单保持不变。');
      const rows=[...result.parcels,...result.orders];const html=rows.map(record=>{const events=L.timelineEntries(record.events),orderEvents=L.timelineEntries(record.order_events);return `<article class="account-history-record"><h3>${esc(record.title||record.carrier||'历史包裹')}</h3><p class="hint">历史保存状态：${esc(statusNames[record.status]||record.status||'未知')} · ${esc(record.carrier||'')} ${esc(record.tracking_number||'')}</p>${record.pickup_code?`<p class="hint">历史取件码（仅供核对）：<strong>${esc(record.pickup_code)}</strong></p>`:''}${record.updated_at?`<p class="history-event-time">来源记录时间：${esc(L.timestampText(record.updated_at))}</p>`:''}${record.seen_at?`<p class="hint">来源查询：${esc(L.timestampText(record.seen_at))}</p>`:''}${record.collected_at?`<p class="history-event-time">完成时间：${esc(L.timestampText(record.collected_at))}</p>`:''}<details><summary>查看原始物流与时间 · ${events.length} 条</summary>${events.map(event=>`<div class="account-history-event"><strong>${esc(L.timestampText(event.time))}</strong><p>${esc(event.text)}</p></div>`).join('')||'<p class="muted">来源未提供轨迹。</p>'}</details>${orderEvents.length?`<details><summary>下单与仓库记录 · ${orderEvents.length} 条</summary>${orderEvents.map(event=>`<div class="account-history-event"><strong>${esc(L.timestampText(event.time))}</strong><p>${esc(event.text)}</p></div>`).join('')}</details>`:''}</article>`;}).join('');
      byId('modal-content').innerHTML=`<p class="history-only-banner">仅查看已保存历史，不代表当前仍待取；不会触发平台查询。</p>${html||'<p class="muted">这个账号没有已保存的历史记录。</p>'}`;refreshPhoneVisibility();
    }catch(error){if(view.active&&byId('modal').open)byId('modal-content').innerHTML=`<p class="error">${esc(error.message||'历史记录暂未读取。')}</p><p class="hint">已有清单保持不变，可稍后再试。</p>`;}
  }
  function renderUnassignedAccounts(){
    const accounts=L.activeAccounts(L.unassignedAccounts(state.phones,state.accounts));
    byId('account-list').innerHTML=accounts.length?accounts.map(accountMarkup).join(''):'<div class="family-unassigned-empty">启用的查询账号均已归属；已停用账号可在上方“查询账号”中查看。</div>';
    const counter=byId('unassigned-account-count');if(counter)counter.textContent=String(accounts.length);
    byId('unassigned-summary-count').textContent=String(accounts.length);byId('family-unassigned-jump').classList.toggle('hidden',accounts.length===0);
  }
  function manageFamilyAccount(id){
    const account=(state.accounts||[]).find(account=>account.id===id);if(!account)return;
    modal(`${accountPhoneCaption(account)} · ${names[account.provider]||account.provider}`,accountMarkup(account,true));
  }
  function manageFamilyPhone(phoneId,provider){
    const phone=currentPhones().find(phone=>phone.id===phoneId);if(!phone)return;
    const group=L.accountsForPhone(phone,state.accounts,provider);
    const providerName=provider?(names[provider]||provider):'账号管理';
    modal(provider?`${providerName}账号管理`:providerName,`<div class="family-modal-profile">${familyIdentityMarkup(phone)}${familyNoteMarkup(phone.note)}</div>`+accountGroupsMarkup(group,true)+`${provider?`<details class="family-account-secondary"><summary>新增独立账号</summary><button type="button" class="secondary wide" data-action="new-family-account" data-phone-id="${esc(phoneId)}" data-provider="${esc(provider)}">另外登录一个${esc(providerName)}账号</button></details>`:''}<details class="family-account-secondary"><summary>调整账号归属</summary><p class="hint">如有账号放错号码，可移到这里。原授权与历史保留。</p><button type="button" class="text-button" data-action="choose-family-account" data-phone-id="${esc(phoneId)}" ${provider?`data-provider="${esc(provider)}"`:''}>把其他账号移到此号码</button></details>`);
  }
  async function connectFamilyPlatform(phoneId,provider,forceNew=false){
    const phone=currentPhones().find(phone=>phone.id===phoneId);if(!phone||!L.availableFamilyProviders(state).includes(provider))return;
    const group=L.accountsForPhone(phone,state.accounts,provider);
    if(!forceNew&&group.length){if(group.length===1&&!L.authorized(group[0])&&L.enabled(group[0]))return connect(group[0].id);manageFamilyPhone(phoneId,provider);return;}
    if(!(state.providers||[]).includes(provider)){toast('此平台尚未启用。');return;}
    if(provider==='fengchao'&&!forceNew)return startFamilySms(phoneId);
    const providerName=names[provider]||provider,context=loginContext({provider},phone),controller=new AbortController();
    loginModal(context,'准备平台账号',`<p class="muted">正在为${esc(phone.owner)} · ${esc(phone.phone)}准备独立平台账号。不会自动发送验证码。</p>`);
    const view={active:true},live=()=>view.active&&activeLoginContext===context&&byId('modal').open;modalCleanup=loginCleanup(()=>{view.active=false;controller.abort();restoreLoginOrigin(context);});
    try{
      const account=await api('/api/accounts',{provider,label:`${phone.owner} · ${providerName}`,owner:phone.owner,phone:phone.phone,phone_id:phone.id},undefined,controller.signal);
      if(!live())return;if(!account?.id)throw new Error('账号创建结果需要核对，请刷新后查看。');
      await refreshLoginDashboard(context,live,controller.signal);if(!live())return;
      // The create response proves only that this empty account exists. It does
      // not prove which platform identity will subsequently authorize it.
      if(!state.accounts.some(item=>item.id===account.id))state.accounts.push({...account,provider,phone_id:phone.id,phone:phone.phone,owner:phone.owner});
      await connect(account.id);
    }catch(error){if(live()){loginModal(context,'连接需要处理',`<p class="error">${esc(error.message)}</p><p class="hint">已有账号和授权会保留，请在家人与账号页面核对。</p>`);modalCleanup=loginCleanup(()=>restoreLoginOrigin(context));}}
  }
  function chooseFamilyAccount(phoneId,provider){
    const phone=currentPhones().find(phone=>phone.id===phoneId);if(!phone)return;
    const phones=new Map(currentPhones().map(item=>[item.id,item])),accounts=(state.accounts||[]).filter(account=>(!provider||account.provider===provider)&&account.phone_id!==phoneId);
    modal(`调整账号归属 · ${phone.phone}`,`<p class="muted">只调整家庭归属，保留原授权与查询历史。选择其他家人名下账号会将它移到${esc(phone.owner)} · ${phoneMarkup(phone.phone)}，不会复制授权。</p><label>已有平台账号<select id="family-existing-account"><option value="">请选择账号</option>${accounts.map(account=>`<option value="${esc(account.id)}">${esc(names[account.provider]||account.provider)} · ${esc(account.label)} · ${esc(L.accountState(account).label)} · ${esc(phones.get(account.phone_id)?.owner||'未归属')}</option>`).join('')}</select></label><button type="button" id="family-assign-existing" class="primary wide" ${accounts.length?'':'disabled'}>保存归属</button><p class="hint">平台亲友关系与下单身份仍以原账号为准。</p><p id="family-identity-error" class="error" role="alert"></p>`);
    const view={active:true};modalCleanup=()=>{view.active=false;};
    byId('family-assign-existing').onclick=async()=>{
      const accountId=byId('family-existing-account').value;if(!accounts.some(account=>account.id===accountId))return;
      const button=byId('family-assign-existing');button.disabled=true;
      try{await api(`/api/accounts/${encodeURIComponent(accountId)}/identity`,{phone_id:phoneId},'PATCH');if(!view.active)return;await load();if(view.active){closeModal();toast('账号归属已保存，原授权与历史继续保留。');}}
      catch(error){if(view.active){byId('family-identity-error').textContent=error.message;button.disabled=false;}}
    };
  }
  function assignFamilyAccount(accountId){
    const account=(state.accounts||[]).find(account=>account.id===accountId);if(!account)return;
    const phones=currentPhones();modal(`调整账号归属 · ${accountPhoneCaption(account)}`,`<p class="muted">${esc(names[account.provider]||account.provider)} · ${esc(account.label)}。修改归属不会重新登录、清除授权或删除包裹历史。</p><label>所属家人与号码<select id="family-account-phone"><option value="">暂不归属任何号码</option>${phones.map(phoneOption).join('')}</select></label><button type="button" id="family-save-identity" class="primary wide">保存归属</button><p id="family-identity-error" class="error" role="alert"></p>`);
    byId('family-account-phone').value=phones.some(phone=>phone.id===account.phone_id)?account.phone_id:'';
    const view={active:true};modalCleanup=()=>{view.active=false;};
    byId('family-save-identity').onclick=async()=>{
      const phoneId=byId('family-account-phone').value;if(phoneId&&!phones.some(phone=>phone.id===phoneId))return;
      const button=byId('family-save-identity');button.disabled=true;
      try{await api(`/api/accounts/${encodeURIComponent(accountId)}/identity`,{phone_id:phoneId||null},'PATCH');if(!view.active)return;await load();if(view.active){closeModal();toast('归属已更新，平台授权继续保留。');}}
      catch(error){if(view.active){byId('family-identity-error').textContent=error.message;button.disabled=false;}}
    };
  }
  function editFamilyPhone(phoneId){
    const phone=currentPhones().find(phone=>phone.id===phoneId);if(!phone)return;
    modal(`编辑家人资料 · ${phone.phone}`,`<p class="phone-number">${phoneMarkup(phone.phone)}</p><p class="hint">本页修改称呼和备注，手机号与已连接账号保持对应。</p><label>称呼<input id="family-edit-owner" maxlength="50" value="${esc(phone.owner)}" required></label><label>备注<input id="family-edit-note" maxlength="200" value="${esc(phone.note||'')}"></label><button type="button" id="family-save-phone" class="primary wide">保存</button><p id="family-phone-error" class="error" role="alert"></p>`);
    const view={active:true};modalCleanup=()=>{view.active=false;};
    byId('family-save-phone').onclick=async()=>{
      const owner=byId('family-edit-owner').value.trim(),note=byId('family-edit-note').value.trim();if(!owner){byId('family-phone-error').textContent='请填写家人称呼。';return;}
      const button=byId('family-save-phone');button.disabled=true;
      try{await api(`/api/phones/${encodeURIComponent(phoneId)}`,{owner,note},'PATCH');if(!view.active)return;await load();if(view.active){closeModal();toast('家人资料已保存。');}}
      catch(error){if(view.active){byId('family-phone-error').textContent=error.message;button.disabled=false;}}
    };
  }
  function errorMarkup(errors,entries=[]){
    return `<ul class="row-errors">${errors.map(error=>{const row=Number(error.row)||0,original=row&&entries[row-1]?entries[row-1].line:row;return `<li>${original?'第 '+original+' 行：':'整批：'}${esc(error.message||'此行需要核对。')}</li>`;}).join('')}</ul>`;
  }
  function importPhones(){
    modal('批量导入家人与号码',`<p class="muted">每行一位家人，称呼与号码可用空格、逗号或制表符分开。只填号码时，默认称呼为“家人＋尾号”。支持完整 +86 号码。</p><label>称呼与完整手机号<textarea id="phone-import-text" class="phone-import-input" spellcheck="false" placeholder="妈妈 19900000001\n爸爸,19900000002\n19900000003"></textarea></label><p class="hint">最多 100 行。先预览再保存；号码已有不同归属时会提示，不会覆盖原称呼。</p><div class="button-row"><button id="phone-import-preview" class="secondary">预览号码</button><button id="phone-import-save" class="primary" disabled>确认导入</button></div><div id="phone-import-errors" role="alert"></div><div id="phone-import-preview-list"></div>`,{wide:true});
    let preview=null;const view={active:true};modalCleanup=()=>{view.active=false;preview=null;};
    const input=byId('phone-import-text'),saveButton=byId('phone-import-save');
    input.oninput=()=>{preview=null;saveButton.disabled=true;byId('phone-import-errors').innerHTML='';byId('phone-import-preview-list').innerHTML='';};
    byId('phone-import-preview').onclick=()=>{
      preview=L.parsePhoneImport(input.value,currentPhones());saveButton.disabled=!!preview.errors.length||!preview.rows.length;
      byId('phone-import-errors').innerHTML=preview.errors.length?errorMarkup(preview.errors):'';
      byId('phone-import-preview-list').innerHTML=preview.entries.length?`<p class="hint">预览 ${preview.entries.length} 个号码${preview.duplicates?'，已合并 '+preview.duplicates+' 行重复输入':''}。确认后才会保存，当前不会发送短信。</p><div class="import-table-wrap"><table class="import-table"><thead><tr><th>行</th><th>称呼</th><th>完整手机号</th><th>备注</th></tr></thead><tbody>${preview.entries.map(p=>`<tr><td>${p.line}</td><td>${esc(p.owner)}</td><td>${phoneMarkup(p.phone)}</td><td>${esc(p.note||'保留原有备注')}</td></tr>`).join('')}</tbody></table></div>`:'';
    };
    saveButton.onclick=async()=>{
      if(!preview||preview.errors.length||!preview.rows.length)return;saveButton.disabled=true;byId('phone-import-errors').innerHTML='';
      try{
        const result=await api('/api/phones/import',{rows:preview.rows});if(!view.active)return;
        if(result.ok!==true)throw new Error('导入结果需要核对，请刷新号码簿。');
        input.value='';await load().catch(()=>{});if(!view.active)return;
        modal('号码已保存',`<div class="workflow-result"><span class="success-symbol">✓</span><h3>已更新家庭号码簿</h3><p class="muted">新增 ${Number(result.created)||0} 个 · 更新 ${Number(result.updated)||0} 个 · 已有 ${Number(result.unchanged)||0} 个</p><p class="hint">接下来可以逐个连接丰巢。每个号码都由你点击发送验证码，不会自动群发。</p><button id="import-connect-next" class="primary wide">连续连接丰巢</button><button id="import-finish" class="secondary wide">完成</button></div>`);
        byId('import-connect-next').onclick=()=>startFamilySms();byId('import-finish').onclick=closeModal;
      }catch(error){if(view.active){byId('phone-import-errors').innerHTML=`<p class="error">${esc(error.message)}</p>`+errorMarkup(error.rowErrors||[],preview.entries);saveButton.disabled=false;}}
    };
  }
  function refreshedPhone(phone){return currentPhones().find(p=>p.id===phone.id)||currentPhones().find(p=>L.canonicalPhone(p.phone)===L.canonicalPhone(phone.phone))||phone;}
  function rememberAuthorized(number,accountId){
    // A confirmed finish response is authorization evidence. Update this exact
    // account/complete phone immediately; a later dashboard remains authoritative.
    for(const phone of (Array.isArray(state.phones)?state.phones:[]).filter(p=>L.canonicalPhone(p.phone)===number)){
      if(!Array.isArray(phone.connections))phone.connections=[];
      let connection=phone.connections.find(c=>c.provider==='fengchao'&&c.account_id===accountId);
      if(!connection){connection={account_id:accountId,provider:'fengchao'};phone.connections.push(connection);}
      Object.assign(connection,{has_credentials:true,enabled:true,status:'connected',login_state:{kind:'authenticated',label:'已登录',tone:'success'}});
    }
    const account=state.accounts.find(a=>a.id===accountId);if(account)Object.assign(account,{has_credentials:true,enabled:true,status:'connected',login_state:{kind:'authenticated',label:'已登录',tone:'success'}});
    renderPhones();
  }
  function progressText(flow,confirmed=false){return `本轮已授权 ${flow.completed} 个 · 尚余 ${Math.max(0,flow.queue.length-flow.index-Number(confirmed))} 个待处理 · 先前已授权 ${flow.skippedAuthorized} 个`;}
  function finishFamily(flow){
    const context=flow.context||activeLoginContext;
    loginModal(context,'本轮丰巢连接已结束',`<div class="workflow-result"><span class="success-symbol">✓</span><h3>本轮完成 ${flow.completed} 个号码授权</h3><p class="muted">先前已授权 ${flow.skippedAuthorized} 个，本轮暂时跳过 ${flow.skippedManual} 个。</p><p class="hint">跳过的号码可稍后继续；关闭后保留原家人列表位置。</p><button id="family-finish" class="primary wide">完成并关闭</button></div>`);modalCleanup=loginCleanup(()=>restoreLoginOrigin(context));byId('family-finish').onclick=closeModal;
  }
  function advanceFamily(flow,skipped=false){
    if(skipped)flow.skippedManual++;flow.index++;if(flow.index>=flow.queue.length){finishFamily(flow);return;}showSmsStep(flow);
  }
  async function startFamilySms(phoneId){
    const selectedPhone=currentPhones().find(phone=>phone.id===phoneId),context=loginContext({provider:'fengchao',owner:'本轮家人'},selectedPhone),controller=new AbortController();
    loginModal(context,'准备连接丰巢','<p class="muted">正在读取号码与已有连接。不会自动发送短信。</p>');
    const launch={active:true},live=()=>launch.active&&activeLoginContext===context&&byId('modal').open;modalCleanup=loginCleanup(()=>{launch.active=false;controller.abort();restoreLoginOrigin(context);});
    await refreshLoginDashboard(context,live,controller.signal);
    if(!live())return;
    const phones=phoneId?currentPhones().filter(p=>p.id===phoneId):currentPhones(),plan=L.familyQueue(phones);
    if(!phones.length){importPhones();return;}
    if(plan.invalid){closeModal();toast('有号码不完整，请先在号码簿核对。');return;}
    const flow={queue:plan.queue,index:0,completed:0,skippedAuthorized:plan.skipped,skippedManual:0,created:new Map(),single:false,context};
    if(!flow.queue.length){finishFamily(flow);return;}showSmsStep(flow);
  }
  function smsLogin(account){
    const mapped=L.phoneForAccount(currentPhones(),account.id);
    const phone=mapped||{id:'',phone:L.canonicalPhone(account.phone_full||account.phone),owner:account.owner||account.label,connections:[]};
    showSmsStep({queue:[phone],index:0,completed:0,skippedAuthorized:0,skippedManual:0,created:new Map(),single:true,account});
  }
  function showSmsStep(flow){
    const phone=refreshedPhone(flow.queue[flow.index]);flow.queue[flow.index]=phone;
    const connection=flow.single?null:L.chooseConnection(phone);
    let context=loginContext(flow.account||{id:connection?.account_id||'',provider:'fengchao'},phone);flow.context=context;
    if(!flow.single&&L.authorized(connection)){
      loginModal(context,'丰巢已授权',`<p class="muted">${esc(phone.owner)}的丰巢授权已经保存，无需重复发送验证码。</p><button id="sms-already-next" class="primary wide">${flow.index+1<flow.queue.length?'本人继续下一个号码':'完成并关闭'}</button>`);
      const view={active:true};modalCleanup=loginCleanup(()=>{view.active=false;restoreLoginOrigin(context);});
      byId('sms-already-next').onclick=()=>{if(!view.active)return;flow.skippedAuthorized++;advanceFamily(flow);};return;
    }
    let accountId=flow.account?.id||connection?.account_id||flow.created.get(L.canonicalPhone(phone.phone))||'';
    let accountEnabled=flow.account?L.enabled(flow.account):connection?L.enabled(connection):true;
    const knownPhone=!!L.canonicalPhone(phone.phone),locked=knownPhone&&(!flow.single||!!phone.id);
    loginModal(context,flow.single?'连接丰巢':`丰巢验证 ${flow.index+1} / ${flow.queue.length}`,`
      <div class="wizard-progress"><span>${esc(phone.owner||'家人')}</span><span id="wizard-current-state" class="pill warning">待短信验证</span></div><p id="wizard-progress-summary" class="hint" role="status">${progressText(flow)}</p>
      <p class="muted">验证码由这个号码的本人或家人接收。只有点击下方按钮才发送短信。</p>
      <form id="family-sms-phone-form"><label>完整手机号<input id="family-sms-phone" type="tel" inputmode="tel" autocomplete="tel" maxlength="14" ${locked?'readonly':''} value="${esc(phone.phone||'')}" required></label><button id="family-sms-send" class="primary wide" type="submit">${accountEnabled?'发送登录验证码':'启用账号并发送验证码'}</button></form>
      <form id="family-sms-code-form" class="hidden"><label>丰巢登录验证码<input id="family-sms-code" inputmode="numeric" autocomplete="one-time-code" pattern="[0-9]{4,12}" minlength="4" maxlength="12" required></label><button id="family-sms-confirm" class="primary wide" type="submit">确认登录</button></form>
      <p id="family-sms-status" class="hint" role="status"></p><div id="family-sms-identity"></div><p id="family-sms-error" class="error" role="alert"></p>
      <div class="button-row wizard-actions"><button id="family-sms-skip" class="secondary">${flow.single?'暂不连接':'跳过这个号码'}</button><button id="family-sms-next" class="primary hidden">${flow.single?'已核对，关闭':flow.index+1<flow.queue.length?`核对完成，继续下一个（剩余 ${flow.queue.length-flow.index-1} 个）`:'已核对，完成并关闭'}</button><button id="family-sms-stop" class="text-button">结束本轮</button></div>
      <p class="hint">发送后需等待 60 秒才能重发。关闭或跳过会停止本页流程；验证码不会保存到浏览器。</p>
    `);
    const step={active:true,busy:false,challenge:'',confirmed:false,sent:false},controller=new AbortController();
    const phoneInput=byId('family-sms-phone'),codeInput=byId('family-sms-code'),sendButton=byId('family-sms-send'),confirmButton=byId('family-sms-confirm');
    const codeForm=byId('family-sms-code-form'),status=byId('family-sms-status'),errorBox=byId('family-sms-error');
    function updateButtons(){
      if(!step.active)return;const number=L.canonicalPhone(phoneInput.value),remaining=L.remainingSeconds(cooldowns.get(number));
      phoneInput.readOnly=locked||step.busy||step.confirmed;
      sendButton.disabled=step.busy||step.confirmed||!!remaining;
      sendButton.textContent=remaining?`${remaining} 秒后可${step.sent?'重发':'发送'}`:step.sent?'重新发送验证码':accountEnabled?'发送登录验证码':'启用账号并发送验证码';
      confirmButton.disabled=step.busy||step.confirmed;
    }
    const timer=setInterval(updateButtons,1000);modalCleanup=loginCleanup(()=>{step.active=false;step.challenge='';codeInput.value='';clearInterval(timer);controller.abort();restoreLoginOrigin(context);});updateButtons();
    phoneInput.oninput=()=>{if(step.challenge){step.challenge='';codeInput.value='';codeForm.classList.add('hidden');status.textContent='号码已更改，请重新发送验证码。';}updateButtons();};
    byId('family-sms-phone-form').onsubmit=async event=>{
      event.preventDefault();if(!step.active||activeLoginContext!==context||step.busy||step.confirmed)return;
      const number=L.canonicalPhone(phoneInput.value);if(!number){errorBox.textContent='请输入完整的 11 位大陆手机号。';return;}
      if(L.remainingSeconds(cooldowns.get(number)))return;
      if(!locked&&number!==context.target.phone){context=loginContext(flow.account||{id:accountId,provider:'fengchao'},{...phone,phone:number});flow.context=context;byId('modal-title').textContent='本次目标：'+loginTitle(context);}
      step.busy=true;errorBox.textContent='';updateButtons();
      try{
        if(!accountId){
          const created=await api('/api/accounts',{provider:'fengchao',label:`${phone.owner||'家人'+number.slice(-4)} · 丰巢`,owner:phone.owner||`家人${number.slice(-4)}`,phone:number,...phone.id?{phone_id:phone.id}:{}},undefined,controller.signal);
          if(!step.active||!byId('modal').open)return;if(!created.id)throw new Error('账号创建未完成，请刷新号码簿后重试。');accountId=created.id;flow.created.set(number,accountId);
          context=loginContext({id:accountId,provider:'fengchao'},{...phone,phone:number});flow.context=context;
        }
        if(!accountEnabled){await api(`/api/accounts/${encodeURIComponent(accountId)}`,{enabled:true},'PATCH',controller.signal);if(!step.active||!byId('modal').open)return;accountEnabled=true;}
        if(!step.active||!byId('modal').open)return;
        cooldowns.set(number,Date.now()+60000);codeInput.value='';
        const result=await api(`/api/accounts/${encodeURIComponent(accountId)}/sms`,{phone:number},undefined,controller.signal);
        if(!step.active||!byId('modal').open)return;
        if(result.status!=='code_sent'||typeof result.challenge_id!=='string'||!result.challenge_id)throw new Error(result.message||'平台尚未确认验证码已发送，请按提示处理。');
        step.challenge=result.challenge_id;step.sent=true;codeForm.classList.remove('hidden');status.textContent=result.message||'验证码已发送，请向号码本人获取并填写。';codeInput.focus();
      }catch(error){if(step.active)errorBox.textContent=error.message;}
      finally{if(step.active){step.busy=false;updateButtons();}}
    };
    codeForm.onsubmit=async event=>{
      event.preventDefault();if(!step.active||activeLoginContext!==context||step.busy||step.confirmed||!step.challenge)return;
      const code=codeInput.value.trim();if(!/^[0-9]{4,12}$/.test(code)){errorBox.textContent='请输入短信中的数字验证码。';return;}
      codeInput.value='';step.busy=true;errorBox.textContent='';updateButtons();
      try{
        const challengeId=step.challenge,result=await api(`/api/auth/${encodeURIComponent(challengeId)}/sms`,{code},undefined,controller.signal);
        if(!step.active||activeLoginContext!==context||!byId('modal').open)return;assertLoginResult(context,result);if(result.status==='identity_required'){reviewLoginIdentity(context,result,challengeId,!flow.single&&flow.index+1<flow.queue.length?()=>{flow.completed++;advanceFamily(flow);}:undefined);return;}if(result.ok!==true&&result.status!=='confirmed')throw new Error('平台尚未确认登录成功，请重试。');
        step.confirmed=true;step.challenge='';flow.completed++;clearInterval(timer);codeForm.classList.add('hidden');sendButton.classList.add('hidden');
        rememberAuthorized(L.canonicalPhone(phoneInput.value),accountId);
        byId('wizard-current-state').textContent='已授权 · 等待查询';byId('wizard-current-state').classList.remove('warning');byId('wizard-current-state').classList.add('connected');
        byId('wizard-progress-summary').textContent=progressText(flow,true);
        status.textContent='丰巢授权已保存，请核对本次目标与平台实际账号；只有你点击才会关闭或继续下一号码。';byId('family-sms-identity').innerHTML=identityMarkup(loginIdentity(result));
        byId('family-sms-skip').classList.add('hidden');byId('family-sms-next').classList.remove('hidden');await refreshLoginDashboard(context,()=>step.active&&byId('modal').open,controller.signal);
      }catch(error){if(step.active){errorBox.textContent=error.message;codeInput.focus();}}
      finally{if(step.active){step.busy=false;updateButtons();}}
    };
    byId('family-sms-skip').onclick=()=>{if(!step.active)return;if(flow.single)closeModal();else advanceFamily(flow,true);};
    byId('family-sms-next').onclick=()=>{if(!step.active||!step.confirmed)return;if(flow.single||flow.index+1>=flow.queue.length)closeModal();else advanceFamily(flow);};
    byId('family-sms-stop').onclick=closeModal;
  }
  function loginLifecycle(expiresIn,flow,live,renew,clockNode,noteNode){
    let clock=null,renewTimer=null;
    const seconds=typeof expiresIn==='number'&&Number.isFinite(expiresIn)&&expiresIn>0&&expiresIn<=86400?expiresIn:null;
    const deadline=seconds===null?null:Date.now()+seconds*1000;
    function stopClock(){if(clock!==null)clearInterval(clock);clock=null;}
    function cancelRenew(){if(renewTimer!==null)clearTimeout(renewTimer);renewTimer=null;if(live())noteNode.textContent='';}
    function tick(){if(!live()){stopClock();return;}const left=deadline===null?null:Math.max(0,Math.ceil((deadline-Date.now())/1000));clockNode.textContent=left===null?'平台未提供登录窗口期限':`登录窗口剩余 ${String(Math.floor(left/60)).padStart(2,'0')}:${String(left%60).padStart(2,'0')}${left===0?' · 等待平台确认是否失效':''}`;if(left===0)stopClock();}
    tick();if(deadline!==null)clock=setInterval(tick,1000);
    return {
      protect(stop=false){flow.protected=true;cancelRenew();if(stop){stopClock();clockNode.textContent='等待本人完成官方验证 · 倒计时显示已暂停';}},
      expired(){stopClock();clockNode.textContent='本次登录已失效，等待重新连接';},
      autoRenew(){
        if(!live()||flow.protected||renewTimer!==null)return;
        if(flow.autoUpdates>=2){noteNode.textContent='已自动更新两次，请手动重新生成二维码。';return;}
        const delay=Math.max(10000,flow.lastAutoAt+10000-Date.now());
        noteNode.textContent='二维码已明确失效，10 秒后自动更新；扫码或进入验证后不自动换码。';
        renewTimer=setTimeout(async()=>{renewTimer=null;if(!live()||flow.protected)return;flow.autoUpdates++;flow.lastAutoAt=Date.now();await renew();},delay);
      },
      confirmed(){cancelRenew();stopClock();clockNode.textContent='授权完成，等待本人核对';},
      cleanup(){stopClock();cancelRenew();}
    };
  }
  async function qrLogin(account,flow={autoUpdates:0,lastAutoAt:0,protected:false}){
    const context=flow.loginContext||(flow.loginContext=loginContext(account)),caption=accountPhoneCaption(account),launch={active:true},request=new AbortController();
    loginModal(context,'请求登录二维码','<div class="qr-box"><p>正在向平台请求登录二维码…</p></div>');
    modalCleanup=loginCleanup(()=>{launch.active=false;request.abort();restoreLoginOrigin(context);});
    let challenge;
    try{challenge=await api(`/api/accounts/${encodeURIComponent(account.id)}/qr`,{},undefined,request.signal);if(!launch.active||!byId('modal').open)return;if(typeof challenge.challenge_id!=='string'||!challenge.challenge_id||typeof challenge.image_url!=='string'||!challenge.image_url.startsWith('/api/'))throw new Error('平台二维码尚未就绪，请重试。');}
    catch(error){if(!launch.active)return;loginModal(context,'连接需要处理',`<p class="error">${escapeHtml(error.message)}</p><button class="secondary wide" id="legacy-qr-retry">重新连接</button><button class="text-button wide" id="fallback-import">导入会话</button>`);byId('legacy-qr-retry').onclick=()=>qrLogin(account,flow);byId('fallback-import').onclick=()=>importSession(account.id);return;}
    loginModal(context,'扫码登录',`<div class="qr-box"><img id="legacy-qr-image" src="${escapeHtml(challenge.image_url)}" alt="平台登录二维码"><p id="qr-status" role="status">等待扫码 · 请用手机淘宝扫描，并在手机确认登录。</p><p id="qr-clock" class="hint"></p><p class="hint">倒计时为本系统登录窗口，官网二维码可能提前失效。</p><p id="qr-renew-note" class="hint" role="status"></p></div><button class="secondary wide" id="renew-qr">重新生成二维码</button>`);
    const view={active:true,timer:null,done:false,expired:false},controller=new AbortController();
    const live=()=>view.active&&activeLoginContext===context&&byId('modal').open,status=byId('qr-status'),image=byId('legacy-qr-image');
    const cycle=loginLifecycle(challenge.expires_in,flow,live,()=>qrLogin(account,flow),byId('qr-clock'),byId('qr-renew-note'));
    modalCleanup=loginCleanup(()=>{view.active=false;clearTimeout(view.timer);controller.abort();cycle.cleanup();image.removeAttribute('src');restoreLoginOrigin(context);});
    byId('renew-qr').onclick=()=>{flow.protected=false;flow.phase='';return qrLogin(account,flow);};
    function expire(){view.expired=true;clearTimeout(view.timer);cycle.expired();image.removeAttribute('src');image.classList.add('hidden');status.textContent='二维码已过期，请重新生成。';cycle.autoRenew();}
    async function pollLegacy(){
      if(!live()||view.done||view.expired)return;
      try{
        const result=await api(`/api/auth/${encodeURIComponent(challenge.challenge_id)}/poll`,{},undefined,controller.signal);if(!live())return;
        if(result.status==='confirmed'||result.status==='identity_required'){
          assertLoginResult(context,result);view.done=true;cycle.confirmed();if(result.status==='identity_required')reviewLoginIdentity(context,result,challenge.challenge_id);else completedLogin(context,result);return;
        }
        if(result.status==='scanned'||['scanned','verifying'].includes(result.phase)){flow.phase=result.phase==='verifying'?'verifying':'scanned';cycle.protect();status.textContent=flow.phase==='verifying'?'官方验证中，请保持手机确认页面。':'已扫码待手机确认，请在手机淘宝中完成确认。';}
        else if(result.status==='verification_required'){cycle.protect(true);status.textContent=result.message||'需要本人验证，请在官方 App 完成验证。';return;}
        else if(result.status==='expired'){expire();return;}
        else if(result.status==='failed'){status.textContent=result.message||'登录未完成，请手动重新生成。';cycle.protect(true);return;}
        else status.textContent=flow.phase==='verifying'?'官方验证中，请保持手机确认页面。':flow.protected?'已扫码待手机确认，请保持当前登录流程。':result.message||'二维码有效 · 等待扫码，请用手机淘宝扫描并确认。';
      }catch(error){if(!live())return;if(error.status===410){expire();return;}status.textContent=error.message;}
      if(live()&&!view.done&&!view.expired)view.timer=setTimeout(pollLegacy,3500);
    }
    await pollLegacy();
  }
  async function browserLogin(account,flow={autoUpdates:0,lastAutoAt:0,protected:false}){
    const context=flow.loginContext||(flow.loginContext=loginContext(account)),phoneCaption=accountPhoneCaption(account),providerName=names[account.provider]||account.provider;
    loginModal(context,'打开官方登录画面',`<p class="muted">正在打开${esc(providerName)}官方登录画面…</p><p class="hint">每个账号使用独立登录画面，不影响其他家人的登录，不会自动发送验证码。</p>`,{wide:true});
    const launch={active:true},launchAbort=new AbortController();modalCleanup=loginCleanup(()=>{launch.active=false;launchAbort.abort();restoreLoginOrigin(context);});
    let challenge;
    try{
      challenge=await api(`/api/accounts/${encodeURIComponent(account.id)}/browser`,{},undefined,launchAbort.signal);
      if(!launch.active||!byId('modal').open)return;
      if(typeof challenge.challenge_id!=='string'||!challenge.challenge_id||!L.browserPoint(0,0,{left:0,top:0,width:1,height:1},challenge.viewport))throw new Error('登录画面尚未就绪，请重试。');
    }catch(error){
      if(!launch.active||!byId('modal').open)return;
      loginModal(context,'官方登录暂未打开',`<p class="error">${esc(error.message)}</p><p class="hint">已有包裹与授权继续保留。可稍后重新打开官方登录画面。</p><button id="browser-login-retry" class="secondary wide">重新打开</button>`);
      byId('browser-login-retry').onclick=()=>browserLogin(account,flow);return;
    }
    const viewport=challenge.viewport,authPath=`/api/browser-auth/${encodeURIComponent(challenge.challenge_id)}`,framePath=authPath+'/frame.png',qrPath=authPath+'/qr.png',hasQr=challenge.mode==='qr',jdInput=account.provider==='jd',largeFrame=jdInput&&viewport.width>760;
    const inputForm=jdInput?`<div class="browser-input-controls browser-jd-input"><form id="browser-text-form"><div class="browser-jd-input-heading"><label for="browser-input-text"><span>画面用于点选，</span><span>文字在此填写</span></label><label class="browser-input-mode-label" for="browser-input-mode"><span class="sr-only">输入方式</span><select id="browser-input-mode"><option value="otp">验证码</option><option value="text">普通输入</option></select></label></div><p id="browser-input-note" class="hint">先点官网验证码框，再填写；只填入，不会提交或发送短信。</p><div class="browser-jd-input-row"><input id="browser-input-text" type="text" maxlength="256" inputmode="numeric" autocomplete="one-time-code" autocapitalize="off" spellcheck="false" aria-describedby="browser-input-note" placeholder="填写验证码"><button id="browser-send-text" class="primary" type="submit">填入选中框</button></div></form></div>`:`<div class="browser-input-controls"><form id="browser-text-form"><label>输入到画面中已选中的输入框<input id="browser-input-text" maxlength="256" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="先点选上方输入框，再填写手机号或验证码"></label><button id="browser-send-text" class="primary wide">输入到官方页面</button></form>`;
    loginModal(context,'官方登录',`
      <div class="browser-login"><div id="browser-qr-pane" class="browser-qr-card${hasQr?'':' hidden'}">
      <h3>用${esc(providerName)} App 扫码登录</h3><p class="muted">请使用原设备上已登录该账号的${esc(providerName)} App「扫一扫」。</p>
      <div id="browser-qr-wrap" class="browser-qr-wrap" aria-busy="true"><img id="browser-login-qr" class="browser-login-qr hidden" width="280" height="280" alt="${esc(providerName)}官方登录二维码" draggable="false"><p id="browser-qr-state" role="status">正在读取官方二维码…</p></div>
      <p class="hint">在手机 App 中核对账号后确认登录；平台要求的额外验证需由本人完成。</p>
      <div class="browser-qr-actions"><button id="browser-qr-regenerate" class="secondary">重新生成二维码</button><button id="browser-show-web" class="text-button">需要网页操作/验证</button></div></div>
      <div id="browser-web-pane" class="browser-web-pane${largeFrame?' browser-web-desktop':''}${hasQr?' hidden':''}">${jdInput?inputForm+`<div class="browser-frame-tools browser-jd-tools"><button id="browser-refresh-frame" class="secondary">刷新画面</button><button id="browser-drag-mode" class="secondary" aria-pressed="false">开启拖动模式</button>${largeFrame?'<button id="browser-toggle-zoom" class="secondary" type="button" aria-pressed="false" aria-controls="browser-frame-wrap">放大画面</button>':''}</div>${largeFrame?'<p id="browser-zoom-note" class="sr-only" role="status">当前适应宽度；放大后可在画面内横向、纵向滚动查看。</p>':''}<details class="browser-jd-help"><summary>操作帮助</summary><p class="hint">画面用于点选。先点官网输入框，再在上方填写文字。放大后可在画面内横向、纵向滚动；需要滑动验证时开启拖动模式，由你手动拖动。获取验证码及提交验证均由你点击官网按钮。</p><p class="hint">这是京东官方网页画面。授权后会话加密保存在后台，手机无需常驻；会话期限由京东决定。</p><div class="browser-frame-tools"><button id="browser-show-qr" class="secondary${hasQr?'':' hidden'}">返回扫码卡</button><button id="browser-restart" class="text-button">重新打开登录</button></div></details>`:`<p class="muted">备用网页操作：这是${esc(providerName)}官方网页画面。请在画面中选择登录方式、输入手机号，并由你点击官方按钮获取验证码。</p>
      <button id="browser-show-qr" class="secondary${hasQr?'':' hidden'}">返回扫码卡</button>
      <p class="hint">授权后的网页会话加密保存在后台，手机无需常驻。额外验证请在官方画面完成；会话期限由${esc(providerName)}决定。</p>
      <div class="browser-frame-tools"><button id="browser-refresh-frame" class="secondary">刷新画面</button><button id="browser-drag-mode" class="secondary" aria-pressed="false">开启拖动模式</button><button id="browser-restart" class="text-button">重新打开登录</button></div>
      <p class="hint">直接点选画面中的输入框或按钮。滑动验证时开启拖动模式，由你手动拖动；关闭后可正常上下浏览本页。</p>
      `}
      <div id="browser-frame-wrap" class="browser-frame-wrap${largeFrame?' browser-frame-desktop':''}" aria-busy="true"${largeFrame?' tabindex="0" role="region" aria-label="京东登录画面，可横向和纵向滚动查看"':''}><img id="browser-login-frame" class="browser-login-frame hidden" width="${Number(viewport.width)}" height="${Number(viewport.height)}" alt="${esc(providerName)}官方登录页面，可直接点选操作" draggable="false" tabindex="0"></div>
      ${jdInput?'<div class="browser-input-controls browser-jd-key-controls">':inputForm}
      <div class="browser-key-controls"><button id="browser-key-tab" class="secondary">下一输入框</button><button id="browser-key-backspace" class="secondary">删除一字</button><button id="browser-key-enter" class="secondary">页面确认 ↵</button><button id="browser-key-left" class="text-button" aria-label="光标左移">光标 ←</button><button id="browser-key-right" class="text-button" aria-label="光标右移">光标 →</button></div>
      <p class="hint">${jdInput?'“填入选中框”只输入文字。请在官网画面核对并点击提交；“页面确认”按键会发送回车。':'“输入到官方页面”只输入文字；“页面确认”会在官方页面按回车。需要发送验证码时，请你点选画面中的官方按钮。'}</p></div></div>
      <p id="browser-login-status" class="browser-login-status" role="status">${esc(challenge.message||(hasQr?`请扫描官方二维码，并在${providerName} App 中确认。`:'请在官方画面完成登录。'))}</p>
      <p id="browser-login-clock" class="hint"></p><p class="hint">倒计时为本系统登录窗口，官网二维码可能提前失效。</p><p id="browser-renew-note" class="hint" role="status"></p>
      <p id="browser-login-error" class="error" role="alert"></p></div>`,{wide:true});
    const view={active:true,pane:hasQr?'qr':'web',qrStatus:challenge.qr_status||'',qrFailed:challenge.qr_status==='failed',serviceNavigation:false,assetEpoch:0,busy:false,frameBusy:false,ready:false,done:false,expired:false,dragMode:false,pointer:null,pollTimer:null,frameAbort:null,frameTimeout:null,requestAbort:new AbortController(),objectUrls:{web:'',qr:''},lastFrameBytes:null,lastFrameAt:0};
    const image=byId('browser-login-frame'),qrImage=byId('browser-login-qr'),input=byId('browser-input-text'),status=byId('browser-login-status'),errorBox=byId('browser-login-error'),frameWrap=byId('browser-frame-wrap');
    if(largeFrame)frameWrap.dataset.zoom='fit';
    const frameError='官方画面暂未刷新，操作已暂停；请点击“刷新画面”重试。';
    const qrError='官方二维码暂未加载。请重新生成二维码，或点击“需要网页操作/验证”继续。';
    const qrNotReadyError='官网二维码尚未就绪，请重新生成，或点击“需要网页操作/验证”继续。';
    const qrFailedMessage=`${providerName}官网已提示二维码失效或加载失败，请点击“重新生成二维码”，或切到网页查看官方提示。`;
    const serviceNavigationMessage='本服务暂时拦住了京东登录跳转，正在核对登录结果。这不表示京东要求额外验证；请保留当前会话，暂勿重复扫码。';
    const keyButtons=[['tab','Tab'],['backspace','Backspace'],['enter','Enter'],['left','ArrowLeft'],['right','ArrowRight']];
    const live=()=>view.active&&activeLoginContext===context&&byId('modal').open;
    const cycle=loginLifecycle(challenge.expires_in,flow,live,()=>browserLogin(account,flow),byId('browser-login-clock'),byId('browser-renew-note'));
    const qrState=byId('browser-qr-state');
    const locked=()=>!live()||view.done||view.expired||view.busy||view.frameBusy;
    function updateControls(){
      if(!live())return;
      const disabled=locked()||view.pane!=='web',localDisabled=!live()||view.done||view.expired||view.pane!=='web';input.disabled=jdInput?localDisabled:disabled;
      if(jdInput)byId('browser-input-mode').disabled=localDisabled;
      byId('browser-send-text').disabled=disabled||!view.ready;
      keyButtons.forEach(([id])=>{byId('browser-key-'+id).disabled=disabled||!view.ready;});
      byId('browser-refresh-frame').disabled=disabled;byId('browser-drag-mode').disabled=disabled||!view.ready;
      if(largeFrame)byId('browser-toggle-zoom').disabled=!live()||view.done||view.expired;
      byId('browser-frame-wrap').setAttribute('aria-busy',String(view.busy||view.frameBusy));
      byId('browser-qr-wrap').setAttribute('aria-busy',String(view.frameBusy&&view.pane==='qr'));
      byId('browser-show-web').disabled=byId('browser-show-qr').disabled=view.done||view.expired;
      byId('browser-qr-regenerate').disabled=view.done;
    }
    function cancelAssetRead(){
      view.assetEpoch++;clearTimeout(view.frameTimeout);view.frameTimeout=null;
      if(view.frameAbort)view.frameAbort.abort();view.frameAbort=null;view.frameBusy=false;
    }
    function releaseImage(kind){
      const target=kind==='qr'?qrImage:image;
      if(view.objectUrls[kind])URL.revokeObjectURL(view.objectUrls[kind]);view.objectUrls[kind]='';
      target.removeAttribute('src');target.classList.add('hidden');
      if(kind==='web')view.lastFrameBytes=null;
      if(kind==='qr')qrState.classList.remove('hidden');
    }
    const canReadQr=()=>!view.serviceNavigation&&!view.qrFailed&&!['loading','unavailable'].includes(view.qrStatus);
    function qrNotice(){
      if(view.serviceNavigation)return serviceNavigationMessage;
      if(view.qrFailed)return qrFailedMessage;
      if(view.qrStatus==='loading')return `${providerName}官网正在加载二维码，请稍候；也可切到网页查看。`;
      if(view.qrStatus==='unavailable')return '当前官方页面未提供可用二维码，请重新生成，或切到网页完成验证。';
      return '';
    }
    function acceptQrStatus(result){
      if(!hasQr||['confirmed','expired'].includes(result.status))return;
      if(result.qr_status==='failed')view.qrFailed=true;
      if(result.status==='pending'&&['ready','loading','failed','unavailable'].includes(result.qr_status))view.qrStatus=result.qr_status;
      if(!canReadQr()){
        if(view.pane==='qr')cancelAssetRead();
        releaseImage('qr');
        qrState.textContent=qrNotice()||'二维码暂不可用，请查看官方网页。';
      }
    }
    async function showPane(kind){
      if(!live()||view.done||view.expired||(kind==='qr'&&!hasQr))return;
      cancelAssetRead();view.pane=kind;view.ready=false;view.pointer=null;view.dragMode=false;input.value='';
      image.classList.remove('drag-mode');byId('browser-drag-mode').setAttribute('aria-pressed','false');byId('browser-drag-mode').textContent='开启拖动模式';
      byId('browser-qr-pane').classList.toggle('hidden',kind!=='qr');byId('browser-web-pane').classList.toggle('hidden',kind!=='web');
      byId('modal').classList.toggle('detail-modal',kind==='web');errorBox.textContent='';updateControls();
      if(kind==='qr'&&qrNotice())status.textContent=qrNotice();
      return refreshPicture(kind,true);
    }
    function expireBrowser(){
      if(!live())return;
      view.expired=true;view.ready=false;view.pointer=null;input.value='';
      clearTimeout(view.pollTimer);view.pollTimer=null;cancelAssetRead();releaseImage('web');releaseImage('qr');
      status.textContent=hasQr&&view.pane==='qr'?'本次二维码已过期或被新授权替代，请点击“重新生成二维码”继续。':'本次登录画面已过期或被新授权替代，请点击“重新打开登录”继续。';
      qrState.textContent='本次二维码已过期，请重新生成。';cycle.expired();if(hasQr)cycle.autoRenew();errorBox.textContent='';updateControls();
    }
    modalCleanup=loginCleanup(()=>{
      view.active=false;view.pointer=null;input.value='';clearTimeout(view.pollTimer);cycle.cleanup();view.requestAbort.abort();cancelAssetRead();releaseImage('web');releaseImage('qr');
      image.onpointerdown=image.onpointerup=image.onpointercancel=image.onkeydown=null;
      restoreLoginOrigin(context);
    });
    function schedulePoll(delay=3500){
      clearTimeout(view.pollTimer);if(live()&&!view.done&&!view.expired)view.pollTimer=setTimeout(pollBrowser,delay);
    }
    async function refreshPicture(kind,force=false){
      if(locked()||view.pane!==kind||(kind==='qr'&&!canReadQr())||(!force&&Date.now()-view.lastFrameAt<800))return;
      const epoch=view.assetEpoch,controller=new AbortController(),target=kind==='qr'?qrImage:image,current=()=>live()&&!view.done&&!view.expired&&view.pane===kind&&view.assetEpoch===epoch&&!controller.signal.aborted;
      let preparedUrl='';
      if(kind==='qr')releaseImage('qr');
      if(jdInput&&kind==='web')view.pointer=null;
      view.lastFrameAt=Date.now();view.frameBusy=true;view.frameAbort=controller;updateControls();
      const timeout=setTimeout(()=>controller.abort(),15000);view.frameTimeout=timeout;
      try{
        const response=await fetch(kind==='qr'?qrPath:framePath,{credentials:'same-origin',cache:'no-store',signal:controller.signal});
        if(!response.ok){const error=new Error('frame_unavailable');error.status=response.status;throw error;}
        const blob=await response.blob();if(blob.type!=='image/png'||blob.size>16*1024*1024)throw new Error('invalid_frame');
        if(!current())return;
        if(jdInput&&kind==='web'){
          const bytes=new Uint8Array(await blob.arrayBuffer());if(!current())return;
          let unchanged=!!view.objectUrls.web&&view.lastFrameBytes?.length===bytes.length;
          if(unchanged)for(let n=0;n<bytes.length;n++)if(bytes[n]!==view.lastFrameBytes[n]){unchanged=false;break;}
          if(!unchanged){
            // Keep the displayed frame, focus and scroll while the next PNG decodes.
            preparedUrl=URL.createObjectURL(blob);const prepared=new Image();prepared.src=preparedUrl;await prepared.decode();if(!current())return;
            const previous=view.objectUrls.web;view.objectUrls.web=preparedUrl;target.src=preparedUrl;preparedUrl='';target.classList.remove('hidden');view.lastFrameBytes=bytes;
            if(previous)URL.revokeObjectURL(previous);
          }
        }else{
          releaseImage(kind);view.objectUrls[kind]=URL.createObjectURL(blob);target.src=view.objectUrls[kind];target.classList.remove('hidden');
          if(target.decode)await target.decode();
        }
        if(!current())return;view.ready=kind==='web';if(kind==='qr'){qrState.textContent=flow.protected?'请保持手机确认页面。':'二维码有效 · 等待扫码';qrState.classList.add('hidden');}if([frameError,qrError,qrNotReadyError].includes(errorBox.textContent))errorBox.textContent='';
      }catch(error){if(live()&&view.assetEpoch===epoch&&view.pane===kind){if(error.status===410)expireBrowser();else{view.ready=false;if(kind==='qr'){releaseImage(kind);qrState.textContent=error.status===409?qrNotReadyError:qrError;}errorBox.textContent=kind==='qr'?(error.status===409?qrNotReadyError:qrError):frameError;}}}
      finally{if(preparedUrl)URL.revokeObjectURL(preparedUrl);clearTimeout(timeout);if(view.frameAbort===controller){view.frameTimeout=null;view.frameAbort=null;view.frameBusy=false;if(live())updateControls();}}
    }
    const refreshFrame=force=>refreshPicture('web',force);
    async function sendInput(body){
      if(locked()||view.pane!=='web'||!view.ready)return;
      cycle.protect();view.busy=true;errorBox.textContent='';updateControls();
      try{await api(authPath+'/input',body,undefined,view.requestAbort.signal);}
      catch(error){if(live()){if(error.status===410)expireBrowser();else errorBox.textContent=error.message;}}
      finally{view.busy=false;if(live()){updateControls();await refreshFrame(true);}}
    }
    async function pollBrowser(){
      view.pollTimer=null;if(!live()||view.done||view.expired)return;
      if(locked()){schedulePoll(1500);return;}
      view.busy=true;updateControls();let confirmed=null,identityRequired=null,showVerification=false,retryDelay=3500;
      try{
        const result=await api(authPath+'/poll',{},undefined,view.requestAbort.signal);if(!live())return;
        if(account.provider==='jd'&&result.status==='pending'&&result.login_problem==='service_navigation')view.serviceNavigation=true;
        else if(result.status!=='pending'||['waiting_scan','scanned','verifying','verification_required'].includes(result.phase))view.serviceNavigation=false;
        const serviceNavigation=result.status==='pending'&&view.serviceNavigation;
        if(serviceNavigation)cycle.protect(); // Cancel a queued QR renewal, retaining this candidate.
        const incomingPhase=result.status==='verification_required'?'verification_required':result.status==='scanned'?'scanned':result.phase;
        if(['scanned','verifying','verification_required'].includes(incomingPhase))flow.phase=incomingPhase;
        const phase=flow.phase||incomingPhase;
        if(['scanned','verifying','verification_required'].includes(phase))cycle.protect(phase==='verification_required');
        acceptQrStatus(result);
        status.textContent=hasQr&&view.pane==='qr'&&result.status==='pending'?(qrNotice()||`二维码有效 · 等待扫码。请用原设备上已登录该账号的${providerName} App「扫一扫」，并在 App 中确认登录。`):result.message||({pending:'请在官方画面完成登录。',verification_required:'请在官方画面完成额外验证，然后继续登录。',confirmed:'授权已保存，正在查询订单。',expired:'本次登录画面已过期，请重新打开。'}[result.status]||'请继续在官方画面操作。');
        if(phase==='scanned')status.textContent='已扫码待手机确认，请在原设备 App 中确认登录。';
        if(phase==='verifying')status.textContent='官方验证中，请保持手机确认页面，暂不更新二维码。';
        if(phase==='verification_required'){status.textContent='需要本人验证 · '+(result.message||'请在官方画面完成额外验证，然后继续登录。');showVerification=true;}
        if(['scanned','verifying','verification_required'].includes(phase))qrState.textContent=status.textContent;
        if(serviceNavigation){status.textContent=serviceNavigationMessage;qrState.textContent=serviceNavigationMessage;}
        if(result.status==='confirmed'||result.status==='identity_required'){assertLoginResult(context,result);view.done=true;input.value='';if(result.status==='confirmed')confirmed=result;else identityRequired=result;releaseImage('qr');}
        else if(result.status==='expired')expireBrowser();
        else if(hasQr&&view.qrFailed)cycle.autoRenew();
      }catch(error){retryDelay=error.status===429?15000:7000;if(live()){if(error.status===410)expireBrowser();else errorBox.textContent=error.message;}}
      finally{
        view.busy=false;if(!live())return;updateControls();
        if(confirmed||identityRequired){cycle.confirmed();if(identityRequired)reviewLoginIdentity(context,identityRequired,challenge.challenge_id);else completedLogin(context,confirmed);return;}
        if(showVerification&&view.pane!=='web')await showPane('web');
        if(!view.expired){if(view.pane==='web')await refreshFrame();else if(canReadQr()&&!view.objectUrls.qr)await refreshPicture('qr');schedulePoll(retryDelay);}
      }
    }
    byId('browser-text-form').onsubmit=async event=>{
      event.preventDefault();if(locked()||!view.ready)return;
      const text=input.value;if(!text||text.length>256){errorBox.textContent='请输入 1 至 256 个字符。';return;}
      input.value='';await sendInput({kind:'type',text});
    };
    if(jdInput){
      const mode=byId('browser-input-mode');
      const applyInputMode=()=>{
        const otp=mode.value==='otp';input.setAttribute('inputmode',otp?'numeric':'text');input.setAttribute('autocomplete',otp?'one-time-code':'off');
        input.setAttribute('placeholder',otp?'填写验证码':'填写文字、手机号或密码');
        byId('browser-input-note').textContent=otp?'先点官网验证码框，再填写；只填入，不会提交或发送短信。':'先点官网对应输入框，再填写；不改动输入内容，只填入，不会提交。';
      };
      mode.value='otp';applyInputMode();mode.onchange=()=>{if(live()&&!view.done&&!view.expired)applyInputMode();};
    }
    keyButtons.forEach(([id,key])=>{byId('browser-key-'+id).onclick=()=>sendInput({kind:'key',key});});
    image.onkeydown=event=>{if(!event.ctrlKey&&!event.metaKey&&!event.altKey&&!event.shiftKey&&['Backspace','Enter','ArrowLeft','ArrowRight'].includes(event.key)){event.preventDefault();return sendInput({kind:'key',key:event.key});}};
    image.onpointerdown=event=>{
      if(locked()||!view.ready||event.isPrimary===false||event.button>0)return;
      const point=L.browserPoint(event.clientX,event.clientY,image.getBoundingClientRect(),viewport);if(!point)return;
      view.pointer={id:event.pointerId,point,clientX:event.clientX,clientY:event.clientY};image.setPointerCapture?.(event.pointerId);
    };
    image.onpointerup=event=>{
      const start=view.pointer;view.pointer=null;if(!start||start.id!==event.pointerId||locked())return;
      const end=L.browserPoint(event.clientX,event.clientY,image.getBoundingClientRect(),viewport);if(!end)return;
      const moved=Math.hypot(event.clientX-start.clientX,event.clientY-start.clientY)>7;
      if(moved&&!view.dragMode)return;
      return sendInput(moved?{kind:'drag',from:start.point,to:end}:{kind:'click',x:end.x,y:end.y});
    };
    image.onpointercancel=()=>{view.pointer=null;};
    byId('browser-drag-mode').onclick=()=>{if(locked())return;view.dragMode=!view.dragMode;image.classList.toggle('drag-mode',view.dragMode);byId('browser-drag-mode').setAttribute('aria-pressed',String(view.dragMode));byId('browser-drag-mode').textContent=view.dragMode?'关闭拖动模式':'开启拖动模式';};
    if(largeFrame)byId('browser-toggle-zoom').onclick=()=>{
      if(!live()||view.done||view.expired)return;
      const actual=frameWrap.dataset.zoom!=='actual';view.pointer=null;
      frameWrap.dataset.zoom=actual?'actual':'fit';frameWrap.scrollLeft=frameWrap.scrollTop=0;
      byId('browser-toggle-zoom').setAttribute('aria-pressed',String(actual));byId('browser-toggle-zoom').textContent=actual?'适应宽度':'放大画面';
      byId('browser-zoom-note').textContent=actual?'当前原始大小；在画面内横向、纵向滚动，点选需要操作的位置。':'当前适应宽度；放大后可在画面内横向、纵向滚动查看。';
    };
    byId('browser-refresh-frame').onclick=()=>{errorBox.textContent='';return refreshFrame();};
    const restart=()=>{flow.protected=false;flow.phase='';return browserLogin(account,flow);};
    byId('browser-restart').onclick=restart;
    byId('browser-qr-regenerate').onclick=restart;
    byId('browser-show-web').onclick=()=>{cycle.protect();return showPane('web');};byId('browser-show-qr').onclick=()=>showPane('qr');
    byId('modal').classList.toggle('detail-modal',!hasQr);if(hasQr&&qrNotice())status.textContent=qrNotice();updateControls();await refreshPicture(view.pane);if(live()&&!view.expired){if(hasQr&&view.qrFailed)cycle.autoRenew();schedulePoll();}
  }
  let placeSettingsAdded=false;
  const placePreferenceKey=value=>String(value||'').normalize('NFKC').replace(/\s+/g,'').toLowerCase();
  function placeAliasData(value){
    const name=(value,max=512)=>typeof value==='string'&&value.trim()&&value.trim().length<=max&&!/[\u0000-\u001f\u007f]/.test(value);
    if(!value||!Array.isArray(value.groups)||value.groups.length>100||!Array.isArray(value.places)||value.places.length>10000)throw new Error('地点设置格式暂时无法核对，原信息继续保留。');
    const ids=new Set();
    const groups=value.groups.map(group=>{
      if(!group||typeof group.id!=='string'||! /^[a-f0-9]{32}$/.test(group.id)||ids.has(group.id)||!name(group.display_name,120)||!Array.isArray(group.aliases)||!group.aliases.length||group.aliases.length>30||!group.aliases.every(alias=>name(alias)))throw new Error('地点设置格式暂时无法核对，原信息继续保留。');
      ids.add(group.id);return {id:group.id,display_name:group.display_name.trim(),aliases:group.aliases.map(alias=>alias.trim())};
    });
    const places=value.places.map(place=>{
      if(!place||!name(place.name)||!Number.isInteger(place.current_count)||place.current_count<0||!Number.isInteger(place.total_count)||place.total_count<place.current_count||typeof place.group_id!=='string'||place.group_id&&!ids.has(place.group_id))throw new Error('地点列表暂时无法核对，原信息继续保留。');
      return {name:place.name.trim(),current_count:place.current_count,total_count:place.total_count,group_id:place.group_id,providers:(Array.isArray(place.providers)?place.providers:[]).filter(provider=>typeof provider==='string'&&provider.length<=40)};
    });
    return {groups,places};
  }
  async function managePickupPlaces(focusPlace='',editId=''){
    modal('整理取件地点','<p class="muted">正在读取地点名称…</p>',{wide:true});
    const opening={active:true},controller=new AbortController();modalCleanup=()=>{opening.active=false;controller.abort();};
    try{
      const [raw,access]=await Promise.all([api('/api/place-aliases',undefined,undefined,controller.signal),api('/api/settings',undefined,undefined,controller.signal)]);
      if(!opening.active||!byId('modal').open)return;
      const data=placeAliasData(raw),canEdit=access.access_mode==='trusted_lan';trustedLan=canEdit;
      const selected=data.groups.find(group=>group.id===editId)||data.groups.find(group=>group.display_name===focusPlace||group.aliases.some(alias=>placePreferenceKey(alias)===placePreferenceKey(focusPlace))),editing=selected?.id||'';
      const checked=new Set((selected?.aliases||[focusPlace]).map(placePreferenceKey)),groupNames=new Map(data.groups.map(group=>[group.id,group.display_name]));
      const options=[...data.places].sort((a,b)=>b.current_count-a.current_count||a.name.localeCompare(b.name,'zh-CN'));
      modal(selected?'编辑地点归一':'整理取件地点',`<div class="place-manager"><p class="hint">只勾选确实同一取件点的名称。仅统一当前待取的显示与筛选；已取和历史保留原名。</p>${canEdit?'':'<p class="place-readonly" role="status">当前可查看设置；修改请连接家中 Wi-Fi。</p>'}<form id="place-alias-form"><label for="place-display-name">统一显示名称<input id="place-display-name" maxlength="120" required autocomplete="off" value="${esc(selected?.display_name||focusPlace)}" placeholder="例如：小区门口驿站"></label><div class="place-choice-header"><label class="sr-only" for="place-name-search">查找地点原名</label><input id="place-name-search" type="search" placeholder="查找地点原名" autocomplete="off"><span id="place-choice-count" role="status"></span></div><fieldset class="place-options"><legend>选择平台原名</legend>${options.length?options.map((place,index)=>`<label id="place-option-${index}" class="place-option"><input id="place-alias-choice-${index}" type="checkbox"><span><strong>${esc(place.name)}</strong><small>当前 ${place.current_count} 件 · 全部 ${place.total_count} 件${place.providers.length?' · '+esc([...new Set(place.providers.map(provider=>names[provider]||provider))].join(' / ')):''}${place.group_id?' · 已归入 '+esc(groupNames.get(place.group_id)):''}</small></span></label>`).join(''):'<p class="muted">暂时没有平台地点。取得包裹地点后可在这里整理。</p>'}</fieldset><div class="place-form-actions"><button id="place-alias-save" class="primary" type="submit">${selected?'保存修改':'保存地点归一'}</button>${selected?'<button id="place-alias-new" class="secondary" type="button">新建一组</button>':''}</div><p id="place-alias-error" class="error" role="alert"></p></form><div class="place-saved"><h3>已保存的归一设置 <span>${data.groups.length} 组</span></h3>${data.groups.length?data.groups.map((group,index)=>`<div class="place-saved-group"><strong>${esc(group.display_name)}</strong><p>${group.aliases.map(esc).join(' / ')}</p><div><button id="place-alias-edit-${index}" class="text-button" type="button">${canEdit?'编辑':'查看'}</button><button id="place-alias-undo-${index}" class="text-button" type="button">撤销归一</button></div></div>`).join(''):'<p class="hint">尚无手工设置。自动归一仍只依据同一包裹、相同有效码的地点证据。</p>'}</div></div>`,{wide:true});
      const view={active:true,busy:false},abort=new AbortController(),live=()=>view.active&&byId('modal').open;
      modalCleanup=()=>{view.active=false;abort.abort();};
      const field=byId('place-display-name'),save=byId('place-alias-save'),error=byId('place-alias-error');field.readOnly=!canEdit;save.disabled=!canEdit||!options.length;
      const eligible=options.map(place=>canEdit&&(!place.group_id||place.group_id===editing));
      const selection=()=>options.filter((_,index)=>eligible[index]&&byId('place-alias-choice-'+index).checked).map(place=>place.name);
      const updateCount=()=>{byId('place-choice-count').textContent=`已选 ${options.filter((_,index)=>byId('place-alias-choice-'+index).checked).length} 个原名`;};
      options.forEach((place,index)=>{const box=byId('place-alias-choice-'+index);box.disabled=!eligible[index];box.checked=checked.has(placePreferenceKey(place.name));box.onchange=updateCount;});updateCount();
      byId('place-name-search').oninput=()=>{const query=placePreferenceKey(byId('place-name-search').value);options.forEach((place,index)=>byId('place-option-'+index).classList.toggle('hidden',!placePreferenceKey(place.name).includes(query)));};
      const commit=async(path,body,method,message)=>{
        if(!live()||!canEdit||view.busy)return;view.busy=true;save.disabled=true;error.textContent='';
        try{await api(path,body,method,abort.signal);if(!live())return;byId('pickup-home-place').value='';byId('pickup-place-filter').value='';closeModal();await load();toast(message);}
        catch(failure){if(live())error.textContent=failure.message;}
        finally{view.busy=false;if(live())save.disabled=!canEdit||!options.length;}
      };
      byId('place-alias-form').onsubmit=async event=>{event.preventDefault();if(!live()||!canEdit||view.busy)return;const aliases=selection(),display=field.value.trim();if(!display||display.length>120||!aliases.length||aliases.length>30){error.textContent='请填写统一名称，并勾选 1 至 30 个原名。';return;}return commit('/api/place-aliases'+(editing?'/'+encodeURIComponent(editing):''),{display_name:display,aliases},editing?'PATCH':'POST','地点显示已更新，原始信息保留。');};
      if(selected)byId('place-alias-new').onclick=()=>managePickupPlaces();
      data.groups.forEach((group,index)=>{byId('place-alias-edit-'+index).onclick=()=>{if(!view.busy)return managePickupPlaces('',group.id);};const undo=byId('place-alias-undo-'+index);undo.disabled=!canEdit;undo.onclick=()=>commit('/api/place-aliases/'+encodeURIComponent(group.id),undefined,'DELETE','已撤销地点归一，恢复平台原名。');});
    }catch(error){if(opening.active&&byId('modal').open)modal('地点设置暂未读取',`<p class="error">${esc(error.message)}</p><p class="hint">包裹和已有地点设置继续保留，请稍后重试。</p>`);}
  }
  let androidReleaseRequest=0;
  async function loadAndroidRelease(){
    const request=++androidReleaseRequest,status=byId('android-release-status'),version=byId('android-release-version'),notes=byId('android-release-notes'),download=byId('android-download');
    const unavailable=message=>{status.textContent=message;version.textContent='';notes.textContent='';notes.classList.add('hidden');download.removeAttribute('href');download.setAttribute('aria-disabled','true');download.setAttribute('tabindex','-1');};
    try{
      // This optional release check must not change platform login or modal state.
      const response=await fetch('/api/mobile-release',{credentials:'same-origin',cache:'no-store'});
      if(request!==androidReleaseRequest)return;
      if(response.status===503){unavailable('正式安装包尚未发布。');return;}
      if(!response.ok)throw new Error('release_unavailable');
      const value=await response.json();if(request!==androidReleaseRequest)return;
      if(value?.schema_version!==1||value.package_id!=='com.familyparcel.app'||!Number.isInteger(value.version_code)||value.version_code<1||typeof value.version_name!=='string'||!value.version_name.trim()||value.version_name.length>80)throw new Error('release_invalid');
      version.textContent=`版本 ${value.version_name.trim()}`;status.textContent='正式安装包已就绪，可直接在安卓手机上下载。';
      notes.textContent=typeof value.notes==='string'?value.notes.slice(0,4000):'';notes.classList.toggle('hidden',!notes.textContent);
      // The server verifies the sibling APK. Never follow a metadata-supplied URL.
      download.setAttribute('href','/api/mobile-release/apk');download.setAttribute('aria-disabled','false');download.removeAttribute('tabindex');
    }catch{if(request===androidReleaseRequest)unavailable('安装包信息暂未取得，请稍后重新打开设置。');}
  }
  function settings(value){
    trustedLan=value.access_mode==='trusted_lan';byId('access-mode').textContent=trustedLan?'家里已免登录':'访问码登录';byId('access-mode').classList.toggle('connected',trustedLan);
    byId('access-mode-note').textContent=trustedLan?'当前家庭网络可直接查看。外网仍使用家庭访问码，浏览器正常保留 30 天登录；清除 Cookie 或更换浏览器需重新输入。':'当前使用浏览器登录。正常保留 30 天；清除 Cookie 或更换浏览器后，需重新输入家庭访问码。';
    byId('logout').textContent=trustedLan?'清除当前浏览器会话':'退出当前设备';
    if(!placeSettingsAdded){byId('attention-center').insertAdjacentHTML('afterend','<div class="settings-card place-settings-card"><div class="settings-title"><h3>取件地点</h3><button type="button" class="secondary" data-action="manage-pickup-places">整理地点</button></div><p class="muted">将同一取件点的不同名称放到一起，可随时撤销。仅在家中 Wi-Fi 修改，平台原名始终保留。</p></div>');placeSettingsAdded=true;}
  }
  root.FamilyParcelUI=Object.freeze({lockerClockMarkup,detail,renderOrders,renderPickupHome,pickupHomeCard,copyPickupCode,applyPickupLayout,showPickupPresentation,setPickupMode,showQueryIssues,showAccountAttention,handleAttentionAction,showParcelSources,renderPhones,renderUnassignedAccounts,manageFamilyAccount,manageFamilyPhone,manageQueryAccounts,showAccountHistory,hasAccount:id=>(state.accounts||[]).some(account=>account.id===id),connectFamilyPlatform,chooseFamilyAccount,assignFamilyAccount,editFamilyPhone,importPhones,startFamilySms,smsLogin,qrLogin,browserLogin,transportStageMarkup,pickupVerificationMarkup,parcelIdentityMarkup,phoneMarkup,phoneTextMarkup,setModalTitle,refreshPhoneVisibility,togglePhoneVisibility,phonesVisible:()=>phonesVisible,loadAndroidRelease,settings,managePickupPlaces,managePhoneOrder,setPhoneSort,renderRefreshStatus,renderServiceInfo,requestRefresh,parcelFilters,refreshPickupFilters,filterSummary,refreshOpenDetail,isTrustedLan:()=>trustedLan});
  byId('import-phones').onclick=importPhones;byId('connect-family').onclick=()=>startFamilySms();
  byId('family-search').oninput=renderPhones;
  byId('family-sort').onchange=()=>setPhoneSort(byId('family-sort').value);
  byId('pickup-layout').onchange=()=>{pickupLayout=['auto','single','double'].includes(byId('pickup-layout').value)?byId('pickup-layout').value:'auto';try{root.localStorage.setItem('family-parcel-pickup-layout',pickupLayout);}catch{}applyPickupLayout();};
  root.addEventListener?.('resize',applyPickupLayout);
  refreshPhoneVisibility();
  document.addEventListener('click',async event=>{
    const button=event.target.closest('button');if(!button||button.disabled)return;
    try{switch(button.dataset.action){
      case'toggle-phone-visibility':togglePhoneVisibility();break;
      case'reload-web-page':if(byId('modal').open){toast('请先完成或关闭当前窗口，再刷新网页。');break;}root.location?.reload();break;
      case'show-query-issues':showQueryIssues();break;
      case'show-pickup-attention':showAccountAttention(true);break;
      case'attention-action':await handleAttentionAction(button.dataset.id,button.dataset.attentionAction);break;
      case'attention-reason':showAttentionReason(button.dataset.id);break;
      case'pickup-presentation':showPickupPresentation();break;
      case'pickup-mode':setPickupMode(button.dataset.mode);break;
      case'pickup-place':byId('pickup-home-place').value=button.dataset.place||'';renderPickupHome();refreshPhoneVisibility();break;
      case'parcel-source-health':showParcelSources(button.dataset.id);break;
      case'manage-pickup-places':await managePickupPlaces(button.dataset.place||'');break;
      case'family-mode':familyMode=['all','connected','attention'].includes(button.dataset.mode)?button.dataset.mode:'all';renderPhones();refreshPhoneVisibility();break;
      case'manage-phone-order':await managePhoneOrder();break;
      case'import-phones':importPhones();break;
      case'phone-connect':await startFamilySms(button.dataset.phoneId);break;
      case'phone-platform':await connectFamilyPlatform(button.dataset.phoneId,button.dataset.provider);break;
      case'new-family-account':await connectFamilyPlatform(button.dataset.phoneId,button.dataset.provider,true);break;
      case'manage-family-account':manageFamilyAccount(button.dataset.id);break;
      case'manage-family-phone':manageFamilyPhone(button.dataset.phoneId);break;
      case'choose-family-account':chooseFamilyAccount(button.dataset.phoneId,button.dataset.provider);break;
      case'assign-family-account':assignFamilyAccount(button.dataset.id);break;
      case'edit-family-phone':editFamilyPhone(button.dataset.phoneId);break;
      case'family-history':closeModal();navigate('activity');break;
      case'family-query-status':showQueryIssues();break;
      case'manage-query-accounts':manageQueryAccounts();break;
      case'account-history':await showAccountHistory(button.dataset.id);break;
      case'family-query-problems':showFamilyQueryProblems(button.dataset.phoneId,button.dataset.provider);break;
      case'family-query-retry':await retryFamilyQuery(button.dataset.id,button);break;
      case'account-query-record':{const account=state.accounts.find(a=>a.id===button.dataset.id);if(account)modal('查询记录 · '+(names[account.provider]||account.provider),accountHealthMarkup(account,true));break;}
      case'clear-family-search':byId('family-search').value='';renderPhones();byId('family-search').focus();break;
      case'jump-family-unassigned':byId('family-unassigned-section').scrollIntoView({block:'start'});byId('unassigned-heading').focus({preventScroll:true});break;
    }}catch(error){toast(error.message);}
  });
  if(!byId('application').classList.contains('hidden'))render();
})(globalThis);
