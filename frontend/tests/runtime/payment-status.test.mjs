import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import ts from "typescript";

const source = readFileSync(new URL("../../src/lib/payment-status.ts", import.meta.url), "utf8");
const js = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 } }).outputText;
const { isUnresolvedPayment, paymentStatusLabel, paymentReturnMessage } = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));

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
  assert.ok(billing.includes('void fetch(base + "/verify"'));
  assert.ok(billing.includes("body: JSON.stringify({ reference })"));
  assert.ok(billing.includes("controller.abort()"));
  assert.ok(billing.includes('document.visibilityState === "visible"'));
  assert.ok(billing.includes("refreshPending"));
  assert.ok(billing.includes("formatAllowanceCountdown"));
});
