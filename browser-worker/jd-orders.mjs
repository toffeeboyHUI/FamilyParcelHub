/** Positive official-page proof for one narrowly observed empty PC scope.
 * No challenge, profile, order action, signature generation or login is run.
 */
import { WorkerError } from './core.mjs';

export const JD_EMPTY_SCOPE='pc_recent_3_months';
const ENTRY='https://order.jd.com/center/list.action?search=0&d=1&s=4096&page=1';
const SESSION='https://passport.jd.com/loginservice.aspx?method=Login&callback=familyParcelSession';
const ROOT_KEYS=new Set(['revision','success','traceId','requestId','recycleType']);
const READS=new Set(['pcorder_center_showOrderToolBarList','pcorder_findOrdersHaveDetailsNew','pcorder_getParentOrderList','pcorder_getOrderSkuStatus','pcorder_getShopDeliveryName','pcorder_isPlusMember','pcorder_getOrderSendBeansList','pcorder_getHouseOrdersState','pcorder_getOrderGiftAssetsByOrderIds','pcorder_isShowReminderBtns','pcorder_center_queryOrderPhraseInfo','pc_search_getAbExpLabel','pcCart_jc_getCartNum','pcdetail_getHighPotentialIdentityInfo']);
const fail=()=>new WorkerError('schema','京东官网尚未同时证明登录有效和近三个月无订单，原记录已保留。');
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));

export function pcEmptyEnvelope(value){
  return !!value&&typeof value==='object'&&!Array.isArray(value)
    &&value.revision===2&&value.success===true&&value.recycleType===0
    &&Object.keys(value).length===5&&Object.keys(value).every(key=>ROOT_KEYS.has(key))
    &&['traceId','requestId'].every(key=>typeof value[key]==='string'&&value[key].length>=1&&value[key].length<=128&&!/[\x00-\x20\x7f]/.test(value[key]));
}
export function emptyInput(value){
  if(!value||typeof value!=='object'||Array.isArray(value)||Object.keys(value).length!==2
      ||value.scope!==JD_EMPTY_SCOPE||typeof value.cookie!=='string'||!value.cookie||value.cookie.length>32000)throw fail();
  const names=new Set(),cookies=[];
  for(const part of value.cookie.split(';')){
    const at=part.indexOf('='),name=part.slice(0,at).trim(),text=part.slice(at+1).trim();
    if(at<1||!/^[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}$/.test(name)||!text||text.length>16384||/[^\x21-\x7e]|;/.test(text)||names.has(name))throw fail();
    names.add(name);cookies.push({name,value:text,domain:'.jd.com',path:'/',secure:true,sameSite:'Lax'});
  }
  if(!names.has('thor')||!names.has('pin'))throw fail();
  return cookies;
}
function pin(cookies){
  const value=cookies.find(cookie=>cookie.name==='pin'&&String(cookie.domain||'').replace(/^\./,'')==='jd.com'&&cookie.path==='/')?.value;
  try{return value?decodeURIComponent(value):'';}catch{return '';}
}
function requestData(request,url){
  const data=new URLSearchParams(url.search);
  if(request.method()==='POST')for(const [name,value]of new URLSearchParams(request.postData()||''))data.set(name,value);
  return data;
}
function queryProof(request,url){
  const data=requestData(request,url);let body;
  try{body=JSON.parse(data.get('body')||'{}');}catch{return false;}
  return body&&typeof body==='object'&&!Array.isArray(body)
    &&Object.keys(body).every(key=>['page','s','d'].includes(key))&&body.page===1&&body.s===4096&&body.d===1
    &&!!data.get('h5st')&&!!data.get('x-api-eid-token');
}
function responseTimeout(promise,ms){
  let timer;return Promise.race([promise,new Promise((_,reject)=>{timer=setTimeout(()=>reject(fail()),ms);})]).finally(()=>clearTimeout(timer));
}

export class JDOrderVerifier{
  constructor({engine,exportCookies,timeout=25000}={}){this.engine=engine;this.exportCookies=exportCookies;this.timeout=timeout;this.queue=Promise.resolve();this.contexts=new Set();this.closed=false;}
  verify(value){
    const cookies=emptyInput(value);
    const action=this.queue.catch(()=>{}).then(()=>this.read(cookies));this.queue=action.then(()=>undefined,()=>undefined);return action;
  }
  async read(cookies){
    if(this.closed)throw fail();let context;
    try{
      const browser=await this.engine();if(this.closed)throw fail();
      context=await browser.newContext({viewport:{width:1280,height:900},locale:'zh-CN',timezoneId:'Asia/Shanghai',deviceScaleFactor:1});
      this.contexts.add(context);await context.addCookies(cookies);
      const session=await context.request.get(SESSION,{headers:{Referer:'https://www.jd.com/'},timeout:15000,failOnStatusCode:false,maxRedirects:0});
      if(session.status()===429)throw new WorkerError('rate_limited','京东限制当前查询频率，请等待冷却，原记录已保留。',429);
      if(session.status()!==200)throw fail();
      const bytes=await responseTimeout(session.body(),15000);if(bytes.length>20000)throw fail();
      let auth;try{auth=JSON.parse(bytes.toString('utf8').replace(/^\s*[A-Za-z_$][\w.$]*\s*\(\s*([\s\S]*)\)\s*;?\s*$/,'$1'));}catch{throw fail();}
      if(auth?.Identity?.IsAuthenticated===false)throw new WorkerError('auth_expired','京东官方确认当前网页登录已失效，原记录已保留。',401);
      if(auth?.Identity?.IsAuthenticated!==true)throw fail();
      let listCount=0,matchedRequest=false,list=null,blocked=null;const pending=new Set();
      const page=await context.newPage();
      context.on('page',extra=>{if(extra!==page)extra.close().catch(()=>{});});
      await context.route('**/*',async route=>{
        const request=route.request();let url;try{url=new URL(request.url())}catch{return route.abort();}
        const safe=url.protocol==='https:'&&!url.username&&!url.password&&(!url.port||url.port==='443');
        let navigation=false,top=false;try{navigation=request.isNavigationRequest();top=navigation&&!request.frame().parentFrame();}catch{}
        // A verification iframe must not be silently blocked while its old
        // empty-list background remains visible. It is a typed failed proof.
        if(navigation&&['safe.jd.com','aq.jd.com','passport.jd.com','plogin.m.jd.com'].includes(url.hostname)){
          blocked=['safe.jd.com','aq.jd.com'].includes(url.hostname)?'verification_required':'auth_expired';return route.abort();
        }
        if(top){
          if(safe&&url.hostname==='order.jd.com'&&url.pathname==='/center/list.action'&&request.method()==='GET')return route.continue();
          blocked=['safe.jd.com','aq.jd.com'].includes(url.hostname)?'verification_required':['passport.jd.com','plogin.m.jd.com'].includes(url.hostname)?'auth_expired':'schema';return route.abort();
        }
        if(!safe)return route.abort();
        if(url.hostname==='api.m.jd.com'&&url.pathname==='/api'){
          const id=requestData(request,url).get('functionId');
          if(id==='pcorder_center_list'&&request.method()==='POST'){
            if(++listCount!==1)return route.abort();matchedRequest=queryProof(request,url);return route.continue();
          }
          return READS.has(id)&&['GET','POST'].includes(request.method())?route.continue():route.abort();
        }
        if((url.hostname==='cactus.jd.com'&&url.pathname==='/request_algo'||['gia.jd.com','gias.jd.com'].includes(url.hostname)&&url.pathname==='/jsTk.do')&&['GET','POST'].includes(request.method()))return route.continue();
        if(url.hostname==='passport.jd.com'&&url.pathname==='/loginservice.aspx'&&request.method()==='GET'&&url.searchParams.get('method')==='Login')return route.continue();
        if(['qr.m.jd.com','plogin.m.jd.com','passport.jd.com','safe.jd.com','aq.jd.com'].includes(url.hostname))return route.abort();
        const official=url.hostname==='jd.com'||url.hostname.endsWith('.jd.com')||url.hostname==='360buyimg.com'||url.hostname.endsWith('.360buyimg.com')||url.hostname==='jstatic.3.cn';
        return official&&request.method()==='GET'&&['script','stylesheet','image','font'].includes(request.resourceType())
          &&!/logout|signout|cancel|payment|confirm|delete|remove|recycle|recover|submit|modify|receiveOrder|addCart/i.test(url.pathname)?route.continue():route.abort();
      });
      context.on('response',response=>{
        let url;try{url=new URL(response.url())}catch{return;}
        if(url.hostname!=='api.m.jd.com'||url.pathname!=='/api'||requestData(response.request(),url).get('functionId')!=='pcorder_center_list')return;
        const task=(async()=>{
          if(response.status()===429)throw new WorkerError('rate_limited','京东限制当前查询频率，原记录已保留。',429);
          if(response.status()!==200)throw fail();
          const length=Number(response.headers?.()['content-length']||0);if(length>3000000)throw fail();
          const body=await responseTimeout(response.body(),15000);if(body.length>3000000)throw fail();
          let raw;try{raw=JSON.parse(body.toString('utf8'));}catch{throw fail();}
          list={valid:pcEmptyEnvelope(raw)};
        })();pending.add(task);task.catch(error=>{list={error};}).finally(()=>pending.delete(task));
      });
      try{await page.goto(ENTRY,{waitUntil:'domcontentloaded',timeout:this.timeout});}catch{if(!blocked)throw fail();}
      const until=Date.now()+this.timeout;while(!list&&!blocked&&Date.now()<until)await wait(100);
      await Promise.allSettled([...pending]);
      if(blocked)throw new WorkerError(blocked,blocked==='verification_required'?'京东要求本人完成官方验证，原记录已保留。':'京东官网未能确认当前订单范围，原记录已保留。',blocked==='auth_expired'?401:409);
      if(list?.error)throw list.error;
      if(!list?.valid||listCount!==1||!matchedRequest||this.closed)throw fail();
      try{await page.waitForSelector('[class^="emptyStateWrapper-"] [class^="message-"]',{state:'visible',timeout:5000});}catch{throw fail();}
      const evidence=await page.evaluate(()=>{
        const url=new URL(location.href),empty=document.querySelector('[class^="emptyStateWrapper-"] [class^="message-"]');
        const visible=node=>!!node&&node.getBoundingClientRect().width>0&&node.getBoundingClientRect().height>0&&getComputedStyle(node).visibility!=='hidden'&&getComputedStyle(node).display!=='none';
        const verification=[...document.querySelectorAll('iframe[src]')].some(frame=>{try{return visible(frame)&&['safe.jd.com','aq.jd.com','passport.jd.com','plogin.m.jd.com'].includes(new URL(frame.src).hostname);}catch{return true;}});
        const failure=[...document.querySelectorAll('[role="alert"],[class^="error"],[class^="Error"],[class^="risk"],[class^="verify"]')].some(node=>visible(node)&&/验证|异常|失败|错误|繁忙|登录/.test(node.textContent));
        const modernRows=[...document.querySelectorAll('[class*="orderCard-"],[class*="orderBody-"],[class*="splitOrderBody-"]')].filter(visible).length;
        return {scope:url.protocol==='https:'&&url.hostname==='order.jd.com'&&url.pathname==='/center/list.action'&&url.searchParams.get('page')==='1'&&url.searchParams.get('d')==='1'&&url.searchParams.get('s')==='4096'&&!url.searchParams.get('keyword')&&!url.searchParams.get('recycleType'),empty:visible(empty)&&empty.textContent.trim()==='没有相关订单哦~',login:!!document.querySelector('#loginname,#nloginpwd,#loginsubmit'),legacyRows:document.querySelectorAll('tbody[id^="tb-"]').length,modernRows,verification,failure};
      });
      if(!evidence||evidence.scope!==true||evidence.empty!==true||evidence.login!==false||evidence.legacyRows!==0||evidence.modernRows!==0||evidence.verification!==false||evidence.failure!==false||this.closed)throw fail();
      const finalCookies=await context.cookies();
      await Promise.allSettled([...pending]);
      // DOM waits and cookie reads yield to late navigation/response events.
      // Recheck the entire proof at its commit boundary, never an old flag.
      if(blocked)throw new WorkerError(blocked,blocked==='verification_required'?'京东要求本人完成官方验证，原记录已保留。':'京东官网未能确认当前订单范围，原记录已保留。',blocked==='auth_expired'?401:409);
      if(list?.error)throw list.error;
      if(this.closed||listCount!==1||!matchedRequest||!list?.valid||!pin(cookies)||pin(finalCookies)!==pin(cookies))throw fail();
      const credentials=this.exportCookies(finalCookies);
      return {schema_version:1,status:'verified_empty',scope:JD_EMPTY_SCOPE,evidence:{authenticated:true,official_empty_component:true,natural_list_empty:true,matched_filters:true,one_list_request:true,same_principal:true},credentials};
    }catch(error){if(error instanceof WorkerError)throw error;throw new WorkerError('upstream_error','京东官网范围核验暂未完成，原登录和记录已保留。');}
    finally{if(context){this.contexts.delete(context);await context.close().catch(()=>{});}}
  }
  async close(){this.closed=true;await Promise.allSettled([...this.contexts].map(context=>context.close()));await this.queue;}
}
