import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const m = {exports:{}};
vm.runInNewContext(ts.transpileModule(readFileSync(new URL("../../src/lib/notification-activity.ts",import.meta.url),"utf8"),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}}).outputText,{exports:m.exports,module:m});
const {parseNotificationActivity} = m.exports;
test("rejects contradictory aggregation and unexpected payloads",()=>{
  const zero={pending:0,sending:0,sent:0,suppressed:0,exhausted:0};
  const start=Date.parse("2026-11-29T00:00:00Z");
  const data={start:new Date(start).toISOString(),end:new Date(start+86400000).toISOString(),totals:zero,by_kind:{failure:zero,recovery:zero},hours:Array.from({length:24},(_,i)=>({start:new Date(start+i*3600000).toISOString(),counts:zero,secret:"not returned"}))};
  assert.equal(parseNotificationActivity(data).hours.length,24);
  assert.equal(Object.hasOwn(parseNotificationActivity(data).hours[0],"secret"),false);
  assert.equal(parseNotificationActivity({...data,totals:{...zero,sent:1}}),null);
  assert.equal(parseNotificationActivity({...data,hours:data.hours.slice(1)}),null);
});

test("optional channel breakdown is reconciled and stripped of unknown metadata", () => {
  const zero = {pending:0,sending:0,sent:0,suppressed:0,exhausted:0};
  const sent = {...zero,sent:1};
  const start = Date.parse("2026-11-29T00:00:00Z");
  const data = {start:new Date(start).toISOString(),end:new Date(start+86400000).toISOString(),
    totals:sent,by_kind:{failure:sent,recovery:zero},
    hours:Array.from({length:24},(_,i)=>({start:new Date(start+i*3600000).toISOString(),counts:i===0?sent:zero}))};
  assert.equal(Object.hasOwn(parseNotificationActivity(data),"by_channel"),false);
  const by_channel = {email:zero,slack:{...sent,url:"secret fixture"},webhook:zero,unknown:zero};
  const parsed = parseNotificationActivity({...data,by_channel});
  assert.equal(parsed.by_channel.slack.sent,1);
  assert.equal(Object.hasOwn(parsed.by_channel.slack,"url"),false);
  assert.equal(parseNotificationActivity({...data,by_channel:{...by_channel,email:sent}}),null);
  assert.equal(parseNotificationActivity({...data,by_channel:{...by_channel,unknown:undefined}}),null);
  assert.equal(parseNotificationActivity({...data,by_channel:null}),null);
});


test("recent history validates bounded metadata without exposing arbitrary fields", () => {
  const zero = {pending:0,sending:0,sent:0,suppressed:0,exhausted:0};
  const start = Date.parse("2026-11-29T00:00:00Z");
  const data = {start:new Date(start).toISOString(),end:new Date(start+86400000).toISOString(),
    totals:zero,by_kind:{failure:zero,recovery:zero},
    hours:Array.from({length:24},(_,i)=>({start:new Date(start+i*3600000).toISOString(),counts:zero}))};
  const row = {id:"a0000000-0000-4000-8000-000000000001",kind:"failure",channel:"slack",
    status:"pending",attempts:0,created_at:new Date(start+1000).toISOString(),sent_at:null,
    secret:"synthetic-private"};
  const recent = {items:[row],has_more:false};
  assert.equal(parseNotificationActivity({...data,recent}).recent.items[0].channel,"slack");
  assert.equal(Object.hasOwn(parseNotificationActivity({...data,recent}).recent.items[0],"secret"),false);
  for (const items of [[row,row],[{...row,channel:"bad"}],[{...row,attempts:-1}],
    [{...row,created_at:new Date(start-1).toISOString()}],
    [{...row,sent_at:"bad"}],Array(26).fill(row)]) {
    assert.equal(parseNotificationActivity({...data,recent:{items,has_more:false}}),null);
  }
  assert.equal(parseNotificationActivity({...data,recent:{...recent,has_more:true}}),null);
});
