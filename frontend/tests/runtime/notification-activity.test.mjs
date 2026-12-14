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
