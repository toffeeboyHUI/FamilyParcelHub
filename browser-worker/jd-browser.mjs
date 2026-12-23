import { randomBytes, createHash } from 'node:crypto';
import { WorkerError, accountId, validateInput } from './core.mjs';
import { JDOrderVerifier } from './jd-orders.mjs';

// ReturnUrl is an official login-page option. Keep the completion destination
// fixed to a read-only JD page instead of relying on the site's HTTP home URL.
export const JD_LOGIN_URL='https://passport.jd.com/new/login.aspx?ReturnUrl='+encodeURIComponent('https://order.jd.com/center/list.action');
export const JD_SESSION_URL='https://passport.jd.com/loginservice.aspx?method=Login&callback=familyParcelJdAuth';
export const JD_VIEWPORT=Object.freeze({width:1280,height:900});
const PNG=Buffer.from([137,80,78,71,13,10,26,10]);
const RESOURCE_DOMAINS=['jd.com','360buyimg.com','360buy.com','jdpay.com','jdcdn.com'];
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const expired=()=>new WorkerError('expired','京东登录画面已关闭或过期，请重新打开该账号的登录。',410);

export function jdNavigation(value){
  try{
    const url=new URL(value);
    if(url.protocol!=='https:'||url.username||url.password||url.port)return false;
    if(url.hostname==='passport.jd.com'||url.hostname==='sso.jd.com'){
      // The official QR script follows a platform-supplied success URL; its
      // authentication path is not a stable client-side contract. Permit only
      // these two exact HTTPS auth hosts, retaining explicit sign-out denial.
      let path=url.pathname;
      try{for(let i=0;i<3;i++){const decoded=decodeURIComponent(path);if(decoded===path)break;path=decoded;}}catch{return false;}
      if(/(?:log[-_]?out|sign[-_]?out)/i.test(path))return false;
      return !['/pay','/payment','/cashier'].includes(path.toLowerCase().replace(/\/+$/,''));
    }
    if(['safe.jd.com','aq.jd.com'].includes(url.hostname))return true; // Normal official manual verification only.
    if(url.hostname==='www.jd.com')return ['/','/index.html'].includes(url.pathname);
    return url.hostname==='order.jd.com'&&url.pathname==='/center/list.action';
  }catch{return false;}
}
function httpsNavigationUpgrade(value){
  try{
    const url=new URL(value);
    if(url.protocol!=='http:'||url.username||url.password||url.port)return null;
    const known=url.hostname==='www.jd.com'&&['/','/index.html'].includes(url.pathname)
      ||url.hostname==='passport.jd.com'&&['/relay/loginRelay','/relay/loginRelay.htm'].includes(url.pathname)
      ||url.hostname==='sso.jd.com'&&['/setCookie','/popup/redirect'].includes(url.pathname);
    if(!known)return null;
    url.protocol='https:';url.hash='';
    if(jdNavigation(url.href))return url.href;
  }catch{}
  return null;
}
function navigationSummary(value,reason){
  try{const url=new URL(value);if(['https:','http:'].includes(url.protocol))return {host:url.hostname.slice(0,253),path:url.pathname.replace(/[^/A-Za-z0-9_.-]/g,'_').slice(0,160),reason,protocol:url.protocol,has_userinfo:!!(url.username||url.password),port:/^[0-9]{1,5}$/.test(url.port)?url.port:''};}catch{}
  return {host:'internal',path:'/',reason,protocol:'internal',has_userinfo:false,port:''};
}
const BLOCKED_FRAME='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>登录跳转提示</title><style>body{margin:0;padding:80px;font:28px/1.8 sans-serif;color:#172b4d;background:#f5f7fa}main{max-width:1000px;margin:auto;background:white;border-radius:20px;padding:48px}h1{font-size:36px}p{margin:24px 0}</style><main><h1>本服务提示：京东登录跳转尚未完成</h1><p>本服务阻止了一个尚未核实的跳转，或浏览器未能打开该页面。这不表示京东要求您进行额外验证。</p><p>正在核对官方登录结果；请保留此窗口。若仍未完成，请重新打开此账号的登录。</p><p>原有账号授权未被替换。</p></main></html>';
function officialResource(value){
  try{const url=new URL(value);return url.protocol==='https:'&&!url.username&&!url.password&&!url.port&&RESOURCE_DOMAINS.some(domain=>url.hostname===domain||url.hostname.endsWith('.'+domain));}catch{return false;}
}
export function pngDimensions(bytes,{qr=false}={}){
  if(!Buffer.isBuffer(bytes)||bytes.length<45||bytes.length>8_000_000||!bytes.subarray(0,8).equals(PNG)||bytes.readUInt32BE(8)!==13||bytes.toString('ascii',12,16)!=='IHDR'||bytes.readUInt32BE(bytes.length-12)!==0||bytes.toString('ascii',bytes.length-8,bytes.length-4)!=='IEND')return null;
  const width=bytes.readUInt32BE(16),height=bytes.readUInt32BE(20);
  return width>0&&height>0&&width<=2048&&height<=2048&&(!qr||(width>=64&&width===height))?{width,height}:null;
}
export function jdQrState(snapshot){
  const verification_required=snapshot?.verification_required===true;
  const phase=verification_required?'verification_required':snapshot?.scanned===true?'scanned':'waiting_scan';
  if(!snapshot||typeof snapshot!=='object')return {qr_status:'unavailable',verification_required,phase};
  if(verification_required)return {qr_status:'unavailable',verification_required,phase};
  if(snapshot.failed===true)return {qr_status:'failed',verification_required,phase};
  let official=false;
  try{const src=new URL(snapshot.src);official=src.protocol==='https:'&&src.hostname==='qr.m.jd.com'&&src.pathname==='/show'&&!src.username&&!src.password&&!src.port;}catch{}
  const ready=snapshot.visible===true&&snapshot.complete===true&&official&&Number.isInteger(snapshot.width)&&snapshot.width>=64&&snapshot.width<=2048&&snapshot.width===snapshot.height;
  return {qr_status:ready?'ready':snapshot.present?'loading':'unavailable',verification_required,phase,
    source_tag:ready?createHash('sha256').update(snapshot.src).digest('hex'):''};
}
export function jdCookieCredentials(cookies,now=Date.now()){
  if(!Array.isArray(cookies)||cookies.length>300)throw new WorkerError('schema','京东网页会话结构无法核对。');
  const values=new Map();
  for(const cookie of cookies){
    // The legacy HTTP adapter accepts a flat parent-domain cookie header.
    // Never promote a host-only cookie into that broader scope.
    if(!cookie||String(cookie.domain||'').replace(/^\./,'')!=='jd.com'||cookie.path!=='/')continue;
    if(typeof cookie.expires==='number'&&cookie.expires>=0&&cookie.expires*1000<=now)continue;
    if(typeof cookie.name!=='string'||!/^[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}$/.test(cookie.name)||typeof cookie.value!=='string'||!cookie.value||cookie.value.length>16384||/[^\x21-\x7e]|;/.test(cookie.value))throw new WorkerError('schema','京东网页会话格式无法安全交付。');
    if(values.has(cookie.name)&&values.get(cookie.name)!==cookie.value)throw new WorkerError('schema','京东网页出现冲突会话，未替换原账号授权。');
    values.set(cookie.name,cookie.value);
  }
  if(!values.get('thor'))throw new WorkerError('verification_required','官网已登录，但未取得可核对的电脑查询会话，请保留原账号并核对官方画面。',409);
  const cookie=[...values].map(([name,value])=>name+'='+value).join('; ');
  if(cookie.length>32000)throw new WorkerError('schema','京东网页会话超出安全上限。');
  return {cookie,query_mode:'pc'};
}
export function authenticatedSession(body){
  if(typeof body!=='string'||body.length>1_000_000)throw new WorkerError('schema','京东登录验证响应结构无法核对。');
  const trimmed=body.trim();let json=trimmed;
  const match=trimmed.match(/^familyParcelJdAuth\s*\(([\s\S]*)\)\s*;?$/);
  if(match)json=match[1];
  let value;try{value=JSON.parse(json);}catch{throw new WorkerError('schema','京东登录验证未返回可确认的数据。');}
  if(!value||typeof value!=='object'||Array.isArray(value)||!value.Identity||typeof value.Identity!=='object'||typeof value.Identity.IsAuthenticated!=='boolean')throw new WorkerError('schema','京东登录验证字段改变，未替换原账号授权。');
  return value.Identity.IsAuthenticated;
}
function serial(holder,task){const next=(holder.queue||Promise.resolve()).catch(()=>{}).then(task);holder.queue=next.then(()=>undefined,()=>undefined);return next;}

/** JD authorization only: independent ephemeral contexts, no cookie/profile file.
 * The injected engine is owned by the existing PDD manager, never closed here.
 */
export class JDAuthManager{
  constructor(options={}){
    this.engine=options.engine;this.clock=options.clock||Date.now;this.ttl=options.ttl||900000;
    this.maxContexts=options.maxContexts||2;this.startCooldown=options.startCooldown??10000;
    this.probeInterval=options.probeInterval??3000;this.qrWait=options.qrWait??4000;
    this.challenges=new Map();this.active=new Map();this.accounts=new Map();this.starts={queue:Promise.resolve()};this.closed=false;
    this.orderVerifier=new JDOrderVerifier({engine:this.engine,exportCookies:jdCookieCredentials});
  }
  verifyEmpty(input){return this.orderVerifier.verify(input);}
  resources(){return {jd_active_login_challenges:[...this.challenges.values()].filter(challenge=>!challenge.closed).length,
    jd_active_order_checks:this.orderVerifier.contexts.size};}
  holder(id){if(!this.accounts.has(id))this.accounts.set(id,{queue:Promise.resolve(),lastStart:-Infinity});return this.accounts.get(id);}
  async release(challenge){
    if(challenge.closed)return;
    challenge.lastNavigation=this.navigationDiagnostic(challenge);
    challenge.closed=true;challenge.delivery=null;
    if(this.active.get(challenge.account_id)===challenge.id)this.active.delete(challenge.account_id);
    const context=challenge.context;challenge.context=null;challenge.page=null;
    if(context)await context.close().catch(()=>{});
  }
  async challenge(id){
    if(this.closed||typeof id!=='string'||!/^[0-9a-f]{48}$/.test(id))throw expired();
    const challenge=this.challenges.get(id);
    if(!challenge||challenge.closed)throw expired();
    if(this.clock()>=challenge.expires_at||challenge.page?.isClosed?.()){await this.release(challenge);throw expired();}
    return challenge;
  }
  async operation(id,task){
    const challenge=await this.challenge(id);
    return serial(challenge,async()=>{await this.challenge(id);try{return await task(challenge);}catch(error){if(error instanceof WorkerError)throw error;throw new WorkerError('upstream_error','京东官方画面操作未完成，原账号授权已保留。');}});
  }
  async start(id){
    accountId(id);if(this.closed)throw expired();
    const holder=this.holder(id);
    return serial(holder,()=>serial(this.starts,async()=>{
      if(this.closed)throw expired();
      await this.cleanup();
      if(this.clock()-holder.lastStart<this.startCooldown)throw new WorkerError('rate_limited','请稍后再打开此京东账号的登录画面。',429);
      const old=this.challenges.get(this.active.get(id));
      const others=[...this.challenges.values()].filter(value=>!value.closed&&value!==old).length;
      if(others>=this.maxContexts)throw new WorkerError('busy','已有京东登录画面正在使用，请完成或关闭后再试。',409);
      if(old)await serial(old,()=>this.release(old));
      let context;
      try{
        const browser=await this.engine();
        context=await browser.newContext({viewport:{...JD_VIEWPORT},locale:'zh-CN',timezoneId:'Asia/Shanghai',deviceScaleFactor:1});
        const navigation={blocked:null};
        await context.route('**/*',async route=>{
          const request=route.request();let top=false;
          try{top=request.isNavigationRequest()&&!request.frame().parentFrame();}catch{}
          if(top){
            const upgraded=httpsNavigationUpgrade(request.url());
            // Upgrade locally: do not send a plaintext request or manufacture
            // any ticket/cookie. The browser then applies normal HTTPS rules.
            if(upgraded){navigation.blocked=null;return route.fulfill({status:307,headers:{location:upgraded,'cache-control':'no-store'},body:''});}
            if(jdNavigation(request.url())){navigation.blocked=null;return route.continue();}
            navigation.blocked=navigationSummary(request.url(),'blocked_navigation');return route.abort();
          }
          return officialResource(request.url())?route.continue():route.abort();
        });
        const page=await context.newPage();page.setDefaultTimeout(8000);page.setDefaultNavigationTimeout(20000);
        context.on('page',extra=>{if(extra!==page)extra.close().catch(()=>{});});
        const challenge={id:randomBytes(24).toString('hex'),account_id:id,context,page,expires_at:this.clock()+this.ttl,
          queue:Promise.resolve(),closed:false,lastProbe:-Infinity,delivery:null,acknowledged:false,navigation,lastPhase:'waiting_scan',lastNavigation:null};
        this.challenges.set(challenge.id,challenge);this.active.set(id,challenge.id);holder.lastStart=this.clock();
        await page.goto(JD_LOGIN_URL,{waitUntil:'domcontentloaded',timeout:20000});
        let snapshot={qr_status:'loading',phase:'waiting_scan'};const deadline=Date.now()+this.qrWait;
        do{snapshot=await this.snapshot(challenge);if(snapshot.qr_status!=='loading'||Date.now()>=deadline)break;await wait(200);}while(true);
        return {challenge_id:challenge.id,status:'pending',viewport:{...JD_VIEWPORT},qr_status:snapshot.qr_status,phase:snapshot.phase,mode:snapshot.qr_status==='ready'?'qr':'web'};
      }catch(error){
        const current=this.challenges.get(this.active.get(id));
        if(current&&current.context===context)await this.release(current);else if(context)await context.close().catch(()=>{});
        if(error instanceof WorkerError)throw error;
        throw new WorkerError('network_error','京东官方登录页尚未打开，原账号授权已保留。',504);
      }
    }));
  }
  navigationDiagnostic(challenge){
    const blocked=challenge.navigation?.blocked;
    if(blocked)return {host:blocked.host,path:blocked.path,reason:blocked.reason,protocol:blocked.protocol,has_userinfo:blocked.has_userinfo,port:blocked.port};
    try{if(challenge.page){const value=challenge.page.url();return navigationSummary(value,jdNavigation(value)?'current_document':'unsupported_document');}}catch{}
    return challenge.lastNavigation?{...challenge.lastNavigation}:null;
  }
  diagnostic(id){
    // Deliberately do not use challenge()/operation(): those expire/close a
    // context. Diagnostics must neither inspect DOM nor make an auth request.
    if(typeof id!=='string'||!/^[0-9a-f]{48}$/.test(id))throw expired();
    const challenge=this.challenges.get(id);if(!challenge)throw expired();
    const phase=['waiting_scan','scanned','verifying','verification_required'].includes(challenge.lastPhase)?challenge.lastPhase:'waiting_scan';
    const status=challenge.acknowledged?'confirmed':challenge.closed||this.clock()>=challenge.expires_at?'expired':challenge.delivery?'confirmed':phase==='verification_required'?'verification_required':'pending';
    const result={status,phase},navigation=this.navigationDiagnostic(challenge);
    if(navigation)result.navigation=navigation;
    return result;
  }
  async snapshot(challenge){
    const value=await this.inspectSnapshot(challenge);
    if(['waiting_scan','scanned','verifying','verification_required'].includes(value.phase))challenge.lastPhase=value.phase;
    challenge.lastNavigation=this.navigationDiagnostic(challenge);
    return value;
  }
  async inspectSnapshot(challenge){
    const current=challenge.page.url();
    // A navigation rejected by this service (or Chrome's resulting error page)
    // is not evidence that JD challenged the person. The fixed session probe
    // below can still verify a legitimately issued parent-domain session.
    if(!jdNavigation(current))return {qr_status:'unavailable',verification_required:false,phase:'verifying'};
    if(['safe.jd.com','aq.jd.com'].includes(new URL(current).hostname))return {qr_status:'unavailable',verification_required:true,phase:'verification_required'};
    let snapshot;
    try{snapshot=await challenge.page.evaluate(()=>{
      const visible=element=>{if(!element)return false;const rect=element.getBoundingClientRect(),style=getComputedStyle(element);return rect.width>0&&rect.height>0&&style.display!=='none'&&style.visibility!=='hidden'&&style.opacity!=='0';};
      const image=document.querySelector('#passport-main-qrcode-img');
      const failed=visible(document.querySelector('.qrcode-error-2016'))||visible(document.querySelector('#J-qrcoderror'));
      const text=document.body?.innerText||'';
      const riskFrame=[...document.querySelectorAll('iframe[src]')].some(frame=>{try{const target=new URL(frame.src,location.href);return visible(frame)&&target.protocol==='https:'&&!target.username&&!target.password&&!target.port&&['safe.jd.com','aq.jd.com'].includes(target.hostname);}catch{return false;}});
      const verification_required=riskFrame||visible(document.querySelector('.qrcode-error-fengkong'))||/(?:拖动|滑动).{0,12}(?:滑块|拼图)|请.{0,12}完成.{0,4}(?:安全|滑块|拼图)验证/.test(text);
      const scanned=visible(document.querySelector('.qrcode-succ'));
      const width=image?.naturalWidth||0,height=image?.naturalHeight||0;
      return {present:!!image,src:image?.currentSrc||image?.src||'',visible:visible(image),complete:image?.complete===true,width,height,failed,verification_required,scanned};
    });}catch{
      if(challenge.page.isClosed?.())throw expired();
      // Execution contexts are normally destroyed during SSO navigation. That
      // transient browser condition is not an official verification challenge.
      const latest=challenge.page.url();
      if(jdNavigation(latest)&&['safe.jd.com','aq.jd.com'].includes(new URL(latest).hostname))return {qr_status:'unavailable',verification_required:true,phase:'verification_required'};
      return {qr_status:'unavailable',verification_required:false,phase:'verifying',inspection_pending:true};
    }
    const after=challenge.page.url();
    if(jdNavigation(after)&&['safe.jd.com','aq.jd.com'].includes(new URL(after).hostname))return {qr_status:'unavailable',verification_required:true,phase:'verification_required'};
    if(!jdNavigation(after))return {qr_status:'unavailable',verification_required:false,phase:'verifying'};
    const state=jdQrState(snapshot);
    if(new URL(after).hostname!=='passport.jd.com'||!['/new/login.aspx','/uc/login','/newPopupLogin','/popupLogin2013'].includes(new URL(after).pathname)){
      state.qr_status='unavailable';state.source_tag='';if(!state.verification_required)state.phase='verifying';
    }
    return state;
  }
  async frame(id){return this.operation(id,async challenge=>{
    if(!jdNavigation(challenge.page.url())){
      // Never screenshot an unknown/error document that could echo a ticket in
      // its URL. This locally rendered message is explicitly service-owned.
      await challenge.page.setContent(BLOCKED_FRAME,{waitUntil:'domcontentloaded',timeout:5000});
    }
    const image=await challenge.page.screenshot({type:'png',fullPage:false});const size=pngDimensions(image);
    if(!size||size.width!==JD_VIEWPORT.width||size.height!==JD_VIEWPORT.height)throw new WorkerError('schema','京东登录画面尺寸无法核对。');
    return image;
  });}
  async qr(id){return this.operation(id,async challenge=>{
    const before=await this.snapshot(challenge);
    if(before.qr_status!=='ready')throw new WorkerError('qr_not_ready','京东官方二维码尚未就绪或已失效，请查看官方画面。',409);
    const image=await challenge.page.locator('#passport-main-qrcode-img').screenshot({type:'png',timeout:5000});
    const after=await this.snapshot(challenge);
    if(!pngDimensions(image,{qr:true})||after.qr_status!=='ready'||before.source_tag!==after.source_tag)throw new WorkerError('qr_not_ready','京东官方二维码正在更新，请查看官方画面。',409);
    return image;
  });}
  async input(id,value){return this.operation(id,async challenge=>{
    const input=validateInput(value,JD_VIEWPORT.width,JD_VIEWPORT.height);
    if(challenge.delivery)throw new WorkerError('confirmed','京东已完成官网验证，正在保存会话。',409);
    if(!jdNavigation(challenge.page.url()))throw new WorkerError('navigation_blocked','本服务尚未完成此登录跳转，请保留画面等待核对或重新打开登录。',409);
    if(input.kind==='click')await challenge.page.mouse.click(input.x,input.y);
    else if(input.kind==='type')await challenge.page.keyboard.insertText(input.text);
    else if(input.kind==='key')await challenge.page.keyboard.press(input.key);
    else{await challenge.page.mouse.move(input.from.x,input.from.y);await challenge.page.mouse.down();try{await challenge.page.mouse.move(input.to.x,input.to.y,{steps:12});}finally{await challenge.page.mouse.up();}}
    return {ok:true,status:'pending'};
  });}
  async poll(id){return this.operation(id,async challenge=>{
    if(challenge.delivery)return structuredClone(challenge.delivery);
    const snapshot=await this.snapshot(challenge);
    const pending={status:snapshot.verification_required?'verification_required':'pending',qr_status:snapshot.qr_status,phase:snapshot.phase};
    // This diagnostic is private RPC metadata only. No URL query, fragment or
    // cookie is included; the main service must not forward it publicly.
    if(challenge.navigation.blocked)pending.navigation={...challenge.navigation.blocked};
    else if(!jdNavigation(challenge.page.url()))pending.navigation=navigationSummary(challenge.page.url(),'unsupported_document');
    if(snapshot.verification_required||snapshot.inspection_pending)return pending;
    if(this.clock()-challenge.lastProbe<this.probeInterval)return pending;
    // Presence is only a reason to make the official read-only probe, never
    // proof of authentication or a reason to replace a saved main session.
    const cookies=await challenge.context.cookies();
    if(!cookies.some(cookie=>cookie?.name==='thor'&&cookie?.value&&String(cookie.domain||'').replace(/^\./,'')==='jd.com'&&cookie.path==='/'&&(typeof cookie.expires!=='number'||cookie.expires<0||cookie.expires*1000>this.clock())))return pending;
    pending.phase='verifying';
    challenge.lastPhase='verifying';
    challenge.lastProbe=this.clock();
    const response=await challenge.context.request.get(JD_SESSION_URL,{timeout:15000,maxRedirects:0,failOnStatusCode:false,headers:{Referer:'https://www.jd.com/'}});
    const status=response.status();
    if(status===429)throw new WorkerError('rate_limited','京东暂时限制登录核对，请稍后再试，原授权已保留。',429);
    if(status===403){challenge.lastPhase='verification_required';return {...pending,status:'verification_required',phase:'verification_required'};}
    if(status===401||status>=300&&status<400)return pending;
    if(status!==200)throw new WorkerError('upstream_error','京东登录核对暂未完成，原授权已保留。');
    const bytes=await response.body();
    if(bytes.length>1_000_000)throw new WorkerError('schema','京东登录验证响应超出安全上限。');
    if(!authenticatedSession(bytes.toString('utf8')))return pending;
    const credentials=jdCookieCredentials(await challenge.context.cookies(),this.clock());
    // A risk/captcha may have appeared while the network probe was in flight.
    // Preserve the human step even when an older session exists in the jar.
    const finalSnapshot=await this.snapshot(challenge);
    if(finalSnapshot.verification_required)return {...pending,status:'verification_required',phase:'verification_required'};
    if(finalSnapshot.inspection_pending)return pending;
    challenge.delivery={status:'confirmed',phase:'verifying',account_id:challenge.account_id,export_id:randomBytes(24).toString('hex'),credentials};
    challenge.lastPhase='verifying';
    return structuredClone(challenge.delivery);
  });}
  async ack(id,exportId){
    const existing=this.challenges.get(id);
    if(existing?.acknowledged&&existing.export_id===exportId)return {ok:true,status:'closed'};
    return this.operation(id,async challenge=>{
      if(typeof exportId!=='string'||!challenge.delivery||exportId!==challenge.delivery.export_id)throw new WorkerError('invalid_input','京东会话保存确认不匹配，原候选会话已保留。',409);
      challenge.acknowledged=true;challenge.export_id=exportId;await this.release(challenge);return {ok:true,status:'closed'};
    });
  }
  async cleanup(){
    for(const [id,challenge]of this.challenges){
      if(!challenge.closed&&this.clock()>=challenge.expires_at)await serial(challenge,()=>this.release(challenge));
      if(challenge.closed&&this.clock()>=challenge.expires_at+this.ttl)this.challenges.delete(id);
    }
  }
  async close(){this.closed=true;await Promise.all([...this.challenges.values()].map(challenge=>serial(challenge,()=>this.release(challenge))));await this.orderVerifier.close();}
}
