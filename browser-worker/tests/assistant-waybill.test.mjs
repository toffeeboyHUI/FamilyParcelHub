import test from 'node:test';
import assert from 'node:assert/strict';
import { matchedCarrier, parseWaybillShipping } from '../assistant-waybill.mjs';

test('read the official parcel annotation and dated trace without phone data', () => {
  const track = 'SYNTHETIC_WAYBILL';
  const value = {trackingNumber:track,shippingId:17,packageInfo:'“合成亲友”收到的包裹',
    traces:[{time:'2026-12-07 10:00:01',info:'合成已放入快递柜，联系电话 19900000000',
      cookies:'SYNTHETIC_SECRET'},{time:'明天',info:'合成预计到站'}]};
  assert.deepEqual(parseWaybillShipping(value,track,'17'),{
    tracking_number:track,carrier_ref:'17',alias:'合成亲友',events:[
      {time:'2026-12-07 10:00:01',text:'合成已放入快递柜，联系电话 199****0000'}]});
  assert.throws(()=>parseWaybillShipping(value,'OTHER_TRACK','17'),{kind:'schema'});
  assert.throws(()=>parseWaybillShipping(value,track,'99'),{kind:'schema'});
});

test('bind old records through a unique carrier on the exact waybill',()=>{
  const pickup={kind:'pickup',data:{combine_list:[{tracking_number:'SYNTHETIC_WAYBILL',shipping_id:17}]}};
  assert.equal(matchedCarrier([pickup],'SYNTHETIC_WAYBILL'),'17');
  assert.throws(()=>matchedCarrier([pickup],'OTHER_TRACK'),{kind:'schema'});
  const conflict={kind:'list',data:{track_info_list:[{tracking_number:'SYNTHETIC_WAYBILL',shipping_id:25}]}};
  assert.throws(()=>matchedCarrier([pickup,conflict],'SYNTHETIC_WAYBILL'),{kind:'schema'});
});
