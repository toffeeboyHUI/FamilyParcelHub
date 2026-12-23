import test from 'node:test';
import assert from 'node:assert/strict';
import {PREVIEW_PAGES,previewRequestPolicy} from '../assistant-preview.mjs';

const origin='https://mobile.yangkeduo.com';
const returned=encodeURIComponent(PREVIEW_PAGES[0]);

test('an official login with an encoded return address needs reauthorization',()=>{
  assert.deepEqual(previewRequestPolicy(`${origin}/login.html?from=${returned}`,'GET','document'),
    {allow:false,reason:'auth_expired'});
});
test('an official verification landing remains blocked and requires the owner',()=>{
  assert.deepEqual(previewRequestPolicy(`${origin}/login_verification.html?from=${returned}`,'GET','document'),
    {allow:false,reason:'verification_required'});
});
for(const url of [
  `http://mobile.yangkeduo.com/login.html?from=${returned}`,
  `https://mobile.yangkeduo.com.evil.invalid/login.html?from=${returned}`,
  `https://user:secret@mobile.yangkeduo.com/login.html?from=${returned}`,
  `https://mobile.yangkeduo.com:443/login.html?from=${returned}`,
  `${origin}/%2flogin.html?from=${returned}`,
  `${origin}/nested/../login.html?from=${returned}`,
  `${origin}/orders.html?from=${returned}`,
])test('malformed or unrelated return navigation does not claim expired login: '+url.split('?')[0],()=>{
  assert.deepEqual(previewRequestPolicy(url,'GET','document'),{allow:false,reason:'blocked'});
});
test('the login classifier cannot permit another request method or resource',()=>{
  const url=`${origin}/login.html?from=${returned}`;
  for(const method of ['POST','PUT','OPTIONS'])assert.deepEqual(previewRequestPolicy(url,method,'document'),{allow:false,reason:'blocked'});
  for(const type of ['fetch','xhr','script','image'])assert.deepEqual(previewRequestPolicy(url,'GET',type),{allow:false,reason:'blocked'});
});
test('existing assistant pages and business API decisions remain available',()=>{
  for(const url of PREVIEW_PAGES)assert.deepEqual(previewRequestPolicy(url,'GET','document'),{allow:true});
  assert.equal(previewRequestPolicy(`${origin}/api/express_trackbox/list`,'POST','fetch').allow,true);
});
