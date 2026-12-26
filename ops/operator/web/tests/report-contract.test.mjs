import assert from 'node:assert/strict';
import test from 'node:test';
import { parseOverview } from '../src/components/ops/ops-api-client.ts';
import {sampleReport} from './sample-report.mjs';
test('valid existing report accepts real zero and missing optional checks, rejects guessed or malformed data',()=>{
  const report=sampleReport();assert.deepEqual(parseOverview(report,1),report);
  report.operations.service={state:'unavailable',checks:{database:null}};assert.equal(parseOverview(report,1).operations.service.state,'unavailable');
  for(const mutate of [r=>delete r.billing.refunds_minor,r=>r.delivery.queue.due=-1,r=>r.delivery.daily[0].date='not-a-date',r=>r.operations.backup={state:'verified',verified_at:null},r=>r.days=7,r=>r.support.open='3']) { const bad=sampleReport();mutate(bad);assert.throws(()=>parseOverview(bad,1),/invalid_report/); }
});
