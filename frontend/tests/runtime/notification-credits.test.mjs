import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const compiled = ts.transpileModule(readFileSync(new URL("../../src/lib/notification-credits.ts", import.meta.url), "utf8"), {compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}}).outputText;
const m = {exports:{}};
vm.runInNewContext(compiled,{exports:m.exports,module:m});
const {parseNotificationCredits} = m.exports;
const valid = {balance:3,offer:{quantity:100,amount_minor:500,currency:"GHS"},paid_admission_available:true,project_hour_limit:5,workspace_hour_limit:20};
test("accepts the authoritative prepaid notification quote and rejects inconsistent values",()=>{
  assert.equal(parseNotificationCredits(valid).offer.quantity,100);
  for(const v of [undefined,null,{}, {...valid,balance:-1}, {...valid,project_hour_limit:21}, {...valid,offer:{...valid.offer,amount_minor:0}}, {...valid,offer:{...valid.offer,currency:"USD"}}, {...valid,paid_admission_available:false}]) assert.equal(parseNotificationCredits(v),null);
  assert.equal(parseNotificationCredits({balance:0,offer:null,paid_admission_available:false,project_hour_limit:null,workspace_hour_limit:null}).offer,null);
});
