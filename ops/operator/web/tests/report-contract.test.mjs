import assert from 'node:assert/strict';
import test from 'node:test';
import { parseLegacyDelivery, parseOverview } from '../src/components/ops/ops-api-client.ts';
import {sampleLegacyDelivery,sampleReport} from './sample-report.mjs';
test('valid existing report accepts real zero and missing optional checks, rejects guessed or malformed data',()=>{
  const report=sampleReport();assert.deepEqual(parseOverview(report,1),report);
  report.operations.service={state:'unavailable',checks:{database:null}};assert.equal(parseOverview(report,1).operations.service.state,'unavailable');
  for(const mutate of [r=>delete r.billing.refunds_minor,r=>r.delivery.queue.due=-1,r=>r.delivery.daily[0].date='not-a-date',r=>r.operations.backup={state:'verified',verified_at:null},r=>r.days=7,r=>r.support.open='3']) { const bad=sampleReport();mutate(bad);assert.throws(()=>parseOverview(bad,1),/invalid_report/); }
});


test('legacy delivery distinguishes zero, bounded unknown and unavailable Go',()=>{
  const report=sampleLegacyDelivery();
  assert.deepEqual(parseLegacyDelivery(report,7),report);
  const capped={...report,queue:null,queue_lower_bound:100001,failed_count:null,failed_count_lower_bound:100001};
  assert.deepEqual(parseLegacyDelivery(capped,7),capped);
  for(const mutate of [
    r=>r.go={available:true,report:{due:0}},
    r=>r.coverage='all_fleet',
    r=>r.window_basis='failed_at',
    r=>r.days=30,
    r=>r.queue.expired=1,
    r=>r.queue.oldest_due_seconds=null,
    r=>r.queue.due=-1,
    r=>r.queue=null,
    r=>r.failed_count=null,
    r=>r.failed_deliveries[0].eventId='not-uuid',
    r=>r.failed_deliveries[0].httpStatus=0,
  ]) {
    const bad=sampleLegacyDelivery();mutate(bad);
    assert.throws(()=>parseLegacyDelivery(bad,7),/invalid_report/);
  }
});
