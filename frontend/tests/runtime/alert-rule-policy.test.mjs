import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const source = readFileSync(new URL("../../src/lib/alert-rule-policy.ts", import.meta.url), "utf8");
const mod = { exports: {} };
vm.runInNewContext(ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText, { exports: mod.exports, module: mod });
const { alertSettingsAccess, legacyFailureEmailAccess, legacyFailureEmailSnapshot, parseAlertEntitlements } = mod.exports;
const paid = {
  tier: "paid", max_alerts_per_hour: 5, recovery: true, recovery_available: true,
  channels: ["email", "webhook"], settings_enabled: true,
};
const free = {
  tier: "free", max_alerts_per_hour: 1, recovery: false, recovery_available: false,
  channels: ["email"], settings_enabled: false,
};
test("a current server entitlement is required, and a paid runtime outage is not a Free plan", () => {
  assert.ok(parseAlertEntitlements(paid));
  assert.ok(parseAlertEntitlements(free));
  const unavailable = parseAlertEntitlements({ ...paid, recovery_available: false, channels: ["email"] });
  assert.equal(unavailable?.tier, "paid");
  assert.equal(unavailable?.recovery_available, false);
  for (const bad of [null, {}, { ...free, max_alerts_per_hour: 5 }, { ...free, channels: ["email", "slack"] },
    { ...free, recovery_available: true }, { ...paid, settings_enabled: "yes" }, { ...paid, channels: ["email", "email"] }]) {
    assert.equal(parseAlertEntitlements(bad), null);
  }
});

test("only a confirmed active rule and server grant unlock shared controls", () => {
  const bothOff = { ...paid, settings_enabled: false };
  assert.equal(alertSettingsAccess(bothOff, "off", "off"), "off");
  assert.equal(alertSettingsAccess(paid, "off", "on"), "enabled");
  assert.equal(alertSettingsAccess(paid, "on", "unconfirmed"), "enabled");
  assert.equal(alertSettingsAccess(bothOff, "on", "off"), "unconfirmed");
  assert.equal(alertSettingsAccess(bothOff, "off", "unconfirmed"), "unconfirmed");
  assert.equal(alertSettingsAccess(bothOff, "unconfirmed", "off"), "unconfirmed");
  assert.equal(alertSettingsAccess(null, "on", "on"), "unconfirmed");
  assert.equal(alertSettingsAccess({ ...paid, recovery_available: false }, "off", "on"), "unconfirmed");
  assert.equal(alertSettingsAccess(free, "off", "unsupported"), "off");
});

test("legacy owner email controls accept the actual Django snapshot but never downgrade explicit entitlements", () => {
  const legacy = { enabled: false, recipient_email: "owner@example.test", recipient_policy: "verified_workspace_owner_only", max_alerts_per_hour: 1, pending_last_24h: 0, suppressed_last_24h: 0 };
  const enabled = { ...legacy, enabled: true };
  assert.equal(legacyFailureEmailAccess(legacy, enabled), true);
  assert.equal(legacyFailureEmailAccess(enabled, legacy), true);
  for (const invalid of [null, {}, { ...legacy, alert_entitlements: undefined }, { ...legacy, alert_entitlements: null }, { ...legacy, alert_entitlements: free }, { ...legacy, enabled: "true" }, { ...legacy, recipient_policy: "anyone" }, { ...legacy, pending_last_24h: -1 }]) {
    assert.equal(legacyFailureEmailSnapshot(invalid), false);
    assert.equal(legacyFailureEmailAccess(legacy, invalid), false);
    assert.equal(legacyFailureEmailAccess(invalid, legacy), false);
  }
  assert.equal(alertSettingsAccess(null, "on", "unsupported"), "unconfirmed");
});
