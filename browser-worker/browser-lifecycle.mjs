import { WorkerError } from './core.mjs';

// One owner for Chromium, shared by PDD queries and JD login/order checks.
// Context creation and engine retirement share a lock: an idle sweep can never
// close the browser between an engine() call and newContext(). Profiles are
// independent encrypted snapshots; closing Chromium does not log accounts out.
export class BrowserLifecycle {
  constructor({launch,clock=Date.now,idleMs=15000,maxContexts=3}={}){
    if(!Number.isSafeInteger(idleMs)||idleMs<0||!Number.isSafeInteger(maxContexts)||maxContexts<1)throw new WorkerError('config','浏览器资源预算无效。',500);
    this.launch=launch;this.clock=clock;this.idleMs=idleMs;this.maxContexts=maxContexts;
    this.browser=null;this.contexts=new Set();this.failedClosures=new Set();this.queue=Promise.resolve();this.idleSince=null;this.closed=false;
    // These are the only browser methods used by the account managers. They
    // never own or close the underlying shared process.
    this.engine=Object.freeze({newContext:options=>this.newContext(options)});
  }
  serial(task){const next=this.queue.catch(()=>{}).then(task);this.queue=next.then(()=>undefined,()=>undefined);return next;}
  resources(){return {browser_running:!!this.browser&&(typeof this.browser.isConnected!=='function'||this.browser.isConnected()),
    live_contexts:this.contexts.size,max_live_contexts:this.maxContexts,idle_shutdown_ms:this.idleMs};}
  async raw(){
    if(this.browser&&typeof this.browser.isConnected==='function'&&!this.browser.isConnected())this.browser=null;
    if(!this.browser){
      const options={headless:true,args:['--disable-dev-shm-usage']};
      try{this.browser=await (this.launch?this.launch(options):(await import('playwright')).chromium.launch(options));}
      catch{throw new WorkerError('unavailable','隔离浏览器暂时无法启动，请检查 worker 安装。',503);}
    }
    return this.browser;
  }
  newContext(options){return this.serial(async()=>{
    if(this.closed)throw new WorkerError('unavailable','浏览器服务正在停止，请稍后再试。',503);
    if(this.browser&&typeof this.browser.isConnected==='function'&&!this.browser.isConnected()){
      this.browser=null;this.contexts.clear();this.failedClosures.clear();this.idleSince=null;
    }
    if(this.contexts.size>=this.maxContexts)throw new WorkerError('busy','当前浏览器正在处理其他账号，请稍后再试。',409);
    const browser=await this.raw();
    let context;
    try{context=await browser.newContext(options);}
    catch{if(!this.contexts.size)this.idleSince=this.clock();throw new WorkerError('unavailable','隔离账号页面暂时无法创建，原有会话已保留。',503);}
    this.contexts.add(context);this.idleSince=null;
    const originalClose=context.close.bind(context),release=()=>{this.failedClosures.delete(context);if(this.contexts.delete(context)&&!this.contexts.size)this.idleSince=this.clock();};
    let closing=null;
    context.close=(...args)=>{
      if(closing)return closing;
      const action=(async()=>{
        try{
          const result=await originalClose(...args);
          // Playwright can resolve a repeated close early after the first
          // attempt entered its closing state and then failed. Its browser's
          // context inventory still retains that live context until exit.
          if(this.contexts.has(context)&&typeof browser.contexts==='function'&&browser.contexts().includes(context)
              &&(typeof browser.isConnected!=='function'||browser.isConnected()))
            throw new WorkerError('unavailable','账号页面尚未退出，浏览器资源将继续回收。',503);
          release();return result;
        }
        catch(error){
          // A rejected close can happen before Playwright sends the browser's
          // close command. Keep this lease counted until an event, successful
          // retry or disconnected process proves the context actually exited.
          if(typeof browser.isConnected==='function'&&!browser.isConnected())release();
          else if(this.contexts.has(context))this.failedClosures.add(context);
          throw error;
        }
      })();
      closing=action;action.then(()=>{closing=null;},()=>{closing=null;});return action;
    };
    // A browser crash or an upstream page closing its own context must also
    // release the lease; explicit close remains idempotent for test doubles.
    context.on?.('close',release);
    return context;
  });}
  cleanup(){return this.serial(async()=>{
    if(!this.browser)return false;
    if(typeof this.browser.isConnected==='function'&&!this.browser.isConnected()){
      this.browser=null;this.contexts.clear();this.failedClosures.clear();this.idleSince=null;return true;
    }
    // Retrying only contexts whose owners requested closure cannot interrupt a
    // different account's active login, verification or read-only query.
    for(const context of [...this.failedClosures])await context.close().catch(()=>{});
    const allClosing=this.contexts.size>0&&[...this.contexts].every(context=>this.failedClosures.has(context));
    if(this.contexts.size&&!allClosing)return false;
    if(!allClosing&&(this.idleSince===null||this.clock()-this.idleSince<this.idleMs))return false;
    const browser=this.browser;
    try{await browser.close();}
    catch{
      // A failed shutdown is not evidence that its process exited. Retain
      // ownership and retry a later sweep instead of starting orphan engines.
      if(typeof browser.isConnected!=='function'||browser.isConnected()){this.idleSince=this.clock();return false;}
    }
    this.browser=null;this.contexts.clear();this.failedClosures.clear();this.idleSince=null;return true;
  });}
  close(){this.closed=true;return this.serial(async()=>{
    await Promise.allSettled([...this.contexts].map(context=>context.close()));
    const browser=this.browser;this.browser=null;this.idleSince=null;
    if(browser)await browser.close().catch(()=>{});
  });}
}
