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

test("notification checkout retains its lock during delayed navigation and ambiguous failures", async () => {
  const source = readFileSync(new URL("../../src/components/billing-manager.tsx", import.meta.url), "utf8");
  const start = source.indexOf("  async function buyNotificationCredits() {");
  const end = source.indexOf("  async function cancelRenewal()", start);
  assert.ok(start >= 0 && end > start);
  const code = ts.transpileModule(source.slice(start, end) + "\nmodule.exports = buyNotificationCredits;", {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  }).outputText;
  for (const outcome of ["success", "conflict", "ambiguous"]) {
    let calls = 0, busy = false, unknown = false, navigations = 0;
    const pending = { current: false };
    const context = {
      module: { exports: null },
      notificationCredits: parseNotificationCredits(valid),
      paidCheckoutPending: pending,
      get paidCheckoutUnknown() { return unknown; },
      get busy() { return busy; },
      setBusy: value => { busy = value; },
      setPaidCheckoutUnknown: value => { unknown = value; },
      base: "/billing", checkoutReturnKey: "test",
      window: { confirm: () => true, location: { assign: () => { navigations++; } } },
      sessionStorage: { setItem() {} }, router: { refresh() {} },
      toast: { error() {} }, formatMoney: () => "GHS 5.00",
      AbortSignal, URL,
      fetch: async () => {
        calls++;
        if (outcome === "ambiguous") throw new Error("connection lost");
        return { status: outcome === "conflict" ? 409 : 200, ok: outcome === "success",
          json: async () => ({ authorization_url: "https://checkout.paystack.com/example" }) };
      },
    };
    vm.runInNewContext(code, context);
    await context.module.exports();
    await context.module.exports();
    assert.equal(calls, outcome === "conflict" ? 2 : 1);
    assert.equal(pending.current, outcome !== "conflict");
    assert.equal(busy, outcome === "success");
    assert.equal(unknown, outcome === "ambiguous");
    assert.equal(navigations, outcome === "success" ? 1 : 0);
  }
});
