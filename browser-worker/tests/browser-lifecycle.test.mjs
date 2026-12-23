import test from 'node:test';
import assert from 'node:assert/strict';
import { BrowserLifecycle } from '../browser-lifecycle.mjs';

// Synthetic Playwright doubles only. No browser, platform, profile or network.
function deferred(){let resolve;const promise=new Promise(value=>{resolve=value;});return {promise,resolve};}
function fixture(options={}){
  let now=0;
  const engines=[];
  const pool=new BrowserLifecycle({clock:()=>now,...options,launch:async configuration=>{
    const browser={configuration,closed:false,closeCalls:0,created:[],isConnected(){return !this.closed;},contexts(){return this.created.filter(context=>!context.closed);},async close(){this.closeCalls++;if(this.closeHook)await this.closeHook();this.closed=true;for(const context of this.created)if(!context.closed)context.crash();},async newContext(metadata){
      if(this.createHook)await this.createHook();
      const events=new Map(),context={metadata,closed:false,closeCalls:0,on(name,fn){events.set(name,fn);},async close(){this.closeCalls++;if(this.closeHook)await this.closeHook();if(this.closeNoop)return;this.closed=true;events.get('close')?.();},crash(){this.closed=true;events.get('close')?.();}};
      this.created.push(context);return context;
    }};
    engines.push(browser);return browser;
  }});
  return {pool,engines,advance(ms){now+=ms;}};
}

test('engine handle and cleanup are lazy until the first actual context',async t=>{
  const f=fixture();t.after(()=>f.pool.close());
  assert.equal(typeof f.pool.engine.newContext,'function');assert.equal(f.engines.length,0);
  assert.equal(await f.pool.cleanup(),false);assert.equal(f.engines.length,0);
});

test('last context release retires Chromium after idle budget and the next operation creates a fresh engine',async t=>{
  const f=fixture();t.after(()=>f.pool.close());
  const first=await f.pool.engine.newContext({storageState:{cookies:[{name:'SYNTHETIC',value:'A'}]}});
  assert.equal(await f.pool.queue,undefined);
  assert.equal(f.pool.contexts.size,1);await first.close();assert.equal(f.pool.contexts.size,0);
  f.advance(14999);assert.equal(await f.pool.cleanup(),false);assert.equal(f.engines[0].closed,false);
  f.advance(1);assert.equal(await f.pool.cleanup(),true);assert.equal(f.engines[0].closed,true);
  const second=await f.pool.engine.newContext({storageState:{cookies:[{name:'SYNTHETIC',value:'B'}]}});
  assert.equal(f.engines.length,2);assert.notEqual(first,second);
  assert.equal(second.metadata.storageState.cookies[0].value,'B');
});

test('JD or login context prevents idle retirement while another query context is released',async t=>{
  const f=fixture({idleMs:0});t.after(()=>f.pool.close());
  const query=await f.pool.engine.newContext({role:'synthetic-query'}),login=await f.pool.engine.newContext({role:'synthetic-login'});
  await query.close();f.advance(60000);assert.equal(await f.pool.cleanup(),false);
  assert.equal(login.closed,false);assert.equal(f.engines[0].closed,false);
  await login.close();assert.equal(await f.pool.cleanup(),true);
});

test('cleanup cannot race an in-flight context creation or silently close its page',async t=>{
  const f=fixture({idleMs:0});t.after(()=>f.pool.close());
  const previous=await f.pool.engine.newContext({});await previous.close();
  const hold=deferred();f.engines[0].createHook=()=>hold.promise;
  const creating=f.pool.engine.newContext({role:'synthetic-active'}),sweep=f.pool.cleanup();
  await Promise.resolve();hold.resolve();const active=await creating;
  assert.equal(await sweep,false);assert.equal(active.closed,false);assert.equal(f.engines[0].closeCalls,0);
});

test('a request arriving during retirement waits and uses a fresh browser rather than the closing one',async t=>{
  const f=fixture({idleMs:0});t.after(()=>f.pool.close());
  const context=await f.pool.engine.newContext({});await context.close();
  const hold=deferred(),entered=deferred();f.engines[0].closeHook=async()=>{entered.resolve();await hold.promise;};
  const sweep=f.pool.cleanup();await entered.promise;
  const creating=f.pool.engine.newContext({role:'synthetic-next'});hold.resolve();
  assert.equal(await sweep,true);const next=await creating;
  assert.equal(f.engines.length,2);assert.equal(f.engines[0].created.length,1);assert.equal(f.engines[1].created[0],next);
});

test('maximum active context budget rejects excess work without evicting another account',async t=>{
  const f=fixture({maxContexts:2});t.after(()=>f.pool.close());
  const outcomes=await Promise.allSettled([0,1,2,3].map(value=>f.pool.engine.newContext({synthetic:value})));
  assert.equal(outcomes.filter(value=>value.status==='fulfilled').length,2);
  assert(outcomes.filter(value=>value.status==='rejected').every(value=>value.reason.kind==='busy'));
  assert.equal(f.engines.length,1);assert.equal(f.engines[0].created.length,2);
  assert(f.engines[0].created.every(context=>!context.closed));
});

test('native context crash and explicit close release one lease only',async t=>{
  const f=fixture({idleMs:0});t.after(()=>f.pool.close());
  const context=await f.pool.engine.newContext({});context.crash();await context.close();
  assert.equal(f.pool.contexts.size,0);assert.equal(await f.pool.cleanup(),true);assert.equal(f.engines[0].closeCalls,1);
});

test('failed browser shutdown stays owned and is retried without launching an orphan engine',async t=>{
  const f=fixture({idleMs:0});t.after(()=>f.pool.close());
  const context=await f.pool.engine.newContext({});await context.close();
  f.engines[0].closeHook=async()=>{throw new Error('SYNTHETIC_PRIVATE_SHUTDOWN');};
  assert.equal(await f.pool.cleanup(),false);assert.equal(f.pool.browser,f.engines[0]);
  const next=await f.pool.engine.newContext({});assert.equal(f.engines.length,1);
  await next.close();delete f.engines[0].closeHook;
  assert.equal(await f.pool.cleanup(),true);assert.equal(f.engines.length,1);
});

test('failed context creation retires an otherwise idle engine, never claims an active lease',async t=>{
  const f=fixture({idleMs:0});t.after(()=>f.pool.close());
  const context=await f.pool.engine.newContext({});await context.close();
  f.engines[0].createHook=async()=>{throw new Error('SYNTHETIC_PRIVATE_FAILURE');};
  await assert.rejects(()=>f.pool.engine.newContext({}),error=>error.kind==='unavailable'&&!error.message.includes('SYNTHETIC'));
  assert.equal(f.pool.contexts.size,0);assert.equal(await f.pool.cleanup(),true);
});

test('a rejected context close keeps its lease and cannot exceed the shared resource budget',async t=>{
  const f=fixture({idleMs:0,maxContexts:3});t.after(()=>f.pool.close());
  const login=await f.pool.engine.newContext({role:'synthetic-login'}),query=await f.pool.engine.newContext({}),other=await f.pool.engine.newContext({});
  query.closeHook=async()=>{throw new Error('SYNTHETIC_CLOSE_REJECTED');};
  await assert.rejects(()=>query.close());
  assert.equal(query.closed,false);assert.equal(f.pool.resources().live_contexts,3);assert.equal(f.pool.failedClosures.has(query),true);
  await assert.rejects(()=>f.pool.engine.newContext({}),error=>error.kind==='busy');
  assert.equal(await f.pool.cleanup(),false);assert.equal(f.engines[0].closeCalls,0);
  assert.equal(login.closed,false);assert.equal(other.closed,false);assert.equal(f.engines[0].contexts().length,3);
});

test('maintenance retries a failed context close without interrupting a different active lease',async t=>{
  const f=fixture({idleMs:0});t.after(()=>f.pool.close());
  const login=await f.pool.engine.newContext({role:'synthetic-jd-verification'}),query=await f.pool.engine.newContext({});
  query.closeHook=async()=>{throw new Error('SYNTHETIC_TRANSIENT_CLOSE');};
  await assert.rejects(()=>query.close());delete query.closeHook;
  assert.equal(await f.pool.cleanup(),false);assert.equal(query.closeCalls,2);assert.equal(query.closed,true);
  assert.equal(login.closed,false);assert.equal(f.engines[0].closeCalls,0);assert.equal(f.pool.failedClosures.size,0);assert.equal(f.pool.contexts.size,1);
  await login.close();assert.equal(await f.pool.cleanup(),true);
});

test('persistent close failures retire the engine only after every remaining lease requested closure',async t=>{
  const f=fixture({idleMs:15000});t.after(()=>f.pool.close());
  const login=await f.pool.engine.newContext({role:'synthetic-login'}),query=await f.pool.engine.newContext({});
  query.closeHook=async()=>{throw new Error('SYNTHETIC_PERSISTENT_CLOSE');};await assert.rejects(()=>query.close());
  assert.equal(await f.pool.cleanup(),false);assert.equal(login.closed,false);assert.equal(f.engines[0].closeCalls,0);
  await login.close();assert.equal(await f.pool.cleanup(),true);
  assert.equal(query.closed,true);assert.equal(f.pool.contexts.size,0);assert.equal(f.pool.failedClosures.size,0);
  await f.pool.engine.newContext({});assert.equal(f.engines.length,2);
});

test('failed fallback shutdown retains failed leases and retries without allowing excess contexts',async t=>{
  const f=fixture({idleMs:0,maxContexts:1});t.after(()=>f.pool.close());
  const context=await f.pool.engine.newContext({});context.closeHook=async()=>{throw new Error('SYNTHETIC_CONTEXT_CLOSE');};
  f.engines[0].closeHook=async()=>{throw new Error('SYNTHETIC_ENGINE_CLOSE');};
  await assert.rejects(()=>context.close());
  for(let attempt=0;attempt<3;attempt++){
    assert.equal(await f.pool.cleanup(),false);assert.equal(f.pool.resources().live_contexts,1);
    await assert.rejects(()=>f.pool.engine.newContext({}),error=>error.kind==='busy');
  }
  assert.equal(f.engines.length,1);delete f.engines[0].closeHook;
  assert.equal(await f.pool.cleanup(),true);assert.equal(context.closed,true);assert.equal(f.pool.contexts.size,0);
});

test('close event followed by a rejected promise releases exactly once and never marks a new lease for cleanup',async t=>{
  const f=fixture({idleMs:0,maxContexts:1});t.after(()=>f.pool.close());
  const old=await f.pool.engine.newContext({});old.closeHook=async()=>{old.crash();throw new Error('SYNTHETIC_CLOSE_EVENT_FIRST');};
  await assert.rejects(()=>old.close());assert.equal(f.pool.failedClosures.size,0);
  const next=await f.pool.engine.newContext({});await assert.rejects(()=>old.close());
  assert.equal(f.pool.contexts.has(next),true);assert.equal(f.pool.failedClosures.size,0);assert.equal(await f.pool.cleanup(),false);assert.equal(next.closed,false);
});

test('a repeated close that resolves without exiting cannot conceal a context still in the browser inventory',async t=>{
  const f=fixture({idleMs:0,maxContexts:2});t.after(()=>f.pool.close());
  const active=await f.pool.engine.newContext({}),context=await f.pool.engine.newContext({});
  context.closeHook=async()=>{throw new Error('SYNTHETIC_FIRST_CLOSE');};await assert.rejects(()=>context.close());
  // Real Playwright can return early once its first close attempt set closing.
  delete context.closeHook;context.closeNoop=true;
  await assert.rejects(()=>context.close(),error=>error.kind==='unavailable');
  assert.equal(await f.pool.cleanup(),false);assert.equal(f.pool.contexts.size,2);assert.equal(f.pool.failedClosures.has(context),true);
  assert.equal(context.closed,false);assert.equal(active.closed,false);assert.equal(f.engines[0].closeCalls,0);
  await assert.rejects(()=>f.pool.engine.newContext({}),error=>error.kind==='busy');
  await active.close();assert.equal(await f.pool.cleanup(),true);assert.equal(context.closed,true);
});

test('a disconnected engine clears failed leases before any replacement engine is launched',async t=>{
  const f=fixture({maxContexts:1});t.after(()=>f.pool.close());
  const context=await f.pool.engine.newContext({});context.closeHook=async()=>{throw new Error('SYNTHETIC_CLOSE');};
  await assert.rejects(()=>context.close());f.engines[0].closed=true;
  assert.equal(await f.pool.cleanup(),true);assert.equal(f.pool.contexts.size,0);assert.equal(f.pool.failedClosures.size,0);
  const fresh=await f.pool.engine.newContext({});assert.equal(f.engines.length,2);assert.equal(f.pool.contexts.has(fresh),true);
});

test('concurrent close requests share one native attempt and failed attempts remain retryable',async t=>{
  const f=fixture({idleMs:0});t.after(()=>f.pool.close());
  const context=await f.pool.engine.newContext({}),gate=deferred();
  context.closeHook=async()=>{await gate.promise;throw new Error('SYNTHETIC_SHARED_CLOSE');};
  const first=context.close(),second=context.close();assert.equal(first,second);gate.resolve();
  const results=await Promise.allSettled([first,second]);assert(results.every(result=>result.status==='rejected'));assert.equal(context.closeCalls,1);
  delete context.closeHook;assert.equal(await f.pool.cleanup(),true);assert.equal(context.closeCalls,2);assert.equal(f.pool.failedClosures.size,0);
});

test('service shutdown cannot reopen Chromium through an already borrowed engine handle',async()=>{
  const f=fixture();await f.pool.close();
  await assert.rejects(()=>f.pool.engine.newContext({}),error=>error.kind==='unavailable');assert.equal(f.engines.length,0);
});

test('a disconnected process cannot strand old leases and permanently block restoration',async t=>{
  const f=fixture({maxContexts:1});t.after(()=>f.pool.close());
  const old=await f.pool.engine.newContext({});f.engines[0].closed=true;
  const fresh=await f.pool.engine.newContext({});assert.equal(f.engines.length,2);assert.equal(f.pool.contexts.size,1);
  await old.close();assert.equal(f.pool.contexts.has(fresh),true);assert.equal(f.pool.contexts.size,1);
});

test('resource settings reject zero context capacity and nonfinite budgets',()=>{
  for(const options of [{maxContexts:0},{maxContexts:NaN},{idleMs:Infinity},{idleMs:-1}])assert.throws(()=>new BrowserLifecycle(options),error=>error.kind==='config');
});
