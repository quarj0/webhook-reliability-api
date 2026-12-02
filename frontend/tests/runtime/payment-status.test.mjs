import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import ts from "typescript";

const source = readFileSync(new URL("../../src/lib/payment-status.ts", import.meta.url), "utf8");
const js = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 } }).outputText;
const { isUnresolvedPayment, paymentStatusLabel, paymentReturnMessage, verifyReturnedPayment } = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));

test("only explicit provider pending has a pending label; unknown states never imply settlement", () => {
  assert.equal(paymentStatusLabel("pending"), "Pending");
  for (const status of ["unverified", "", "unpaid", "mismatch", "unknown", "processing"]) {
    assert.equal(paymentStatusLabel(status), "Verifying");
    assert.match(paymentReturnMessage(status), /checking your payment/);
  }
  assert.equal(paymentStatusLabel("review_required"), "Under review");
  assert.match(paymentReturnMessage("review_required"), /under review/);
});

test("terminal outcomes stop history polling and retain truthful return messages", () => {
  for (const status of ["succeeded", "failed", "abandoned", "refunded"]) {
    assert.equal(isUnresolvedPayment(status), false);
  }
  for (const status of ["pending", "unverified", "review_required"]) assert.equal(isUnresolvedPayment(status), true);
  assert.match(paymentReturnMessage("succeeded"), /billing has been updated/);
  assert.match(paymentReturnMessage("already"), /billing has been updated/);
  assert.match(paymentReturnMessage("failed"), /No plan or credits/);
  assert.match(paymentReturnMessage("refunded"), /refunded/);
});

test("billing callback remains automatic without a manual verify button or a new charge", () => {
  const billing = readFileSync(new URL("../../src/components/billing-manager.tsx", import.meta.url), "utf8");
  assert.ok(!billing.includes("Verify payment"));
  assert.ok(!billing.includes("onClick={() => void verify(reference)}"));
  assert.ok(billing.includes('await fetch(base + "/verify"'));
  assert.ok(billing.includes('void verifyReturnedPayment('));
  assert.ok(billing.includes('AbortSignal.timeout(20000)'));
  assert.ok(billing.includes("body: JSON.stringify({ reference })"));
  assert.ok(billing.includes("controller.abort()"));
  assert.ok(billing.includes('document.visibilityState === "visible"'));
  assert.ok(billing.includes("refreshPending"));
  assert.ok(billing.includes("formatAllowanceCountdown"));
});

test("retry same verification after outage and pending, then stop on success", async () => {
  const controller = new AbortController();
  const delays = [], results = [];
  let calls = 0;
  await verifyReturnedPayment(async () => {
    calls++;
    if (calls === 1) throw new Error("transient");
    return { status: calls === 2 ? "pending" : "succeeded", retry: true };
  }, controller.signal, status => results.push(status), async ms => { delays.push(ms); });
  assert.equal(calls, 3);
  assert.deepEqual(delays, [16000, 32000]);
  assert.deepEqual(results, ["unverified", "pending", "succeeded"]);
});

test("unresolved outcomes are bounded and permanent errors stop", async () => {
  const signal = new AbortController().signal;
  let calls = 0;
  const results = [];
  await verifyReturnedPayment(async () => {
    calls++;
    return { status: "unpaid", retry: true };
  }, signal, status => results.push(status), async () => {});
  assert.equal(calls, 4);
  assert.equal(results.at(-1), "verification_delayed");
  assert.match(paymentReturnMessage(results.at(-1)), /delayed/);
  calls = 0;
  await verifyReturnedPayment(async () => {
    calls++;
    return { status: "unverified", retry: false };
  }, signal, () => {}, async () => {});
  assert.equal(calls, 1);
});

test("aborting a delayed verification prevents another request", async () => {
  const controller = new AbortController();
  let calls = 0;
  const results = [];
  await verifyReturnedPayment(async () => {
    calls++;
    return { status: "pending", retry: true };
  }, controller.signal, status => results.push(status), async () => controller.abort());
  assert.equal(calls, 1);
  assert.deepEqual(results, ["pending"]);
});
