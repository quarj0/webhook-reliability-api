import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const require = createRequire(import.meta.url);
const source = readFileSync(new URL("../../src/lib/alert-allowance.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
const m = { exports: {} };
vm.runInNewContext(compiled, { exports: m.exports, module: m, require });
const { includedAlertLimit, alertLimitConfirmed, parseWorkspaceNotificationBudget } = m.exports;
test("only an explicit supported integer limit enables the new setting", () => {
  for (const value of [undefined, null, "1", true, 0, 6, 1.5]) assert.equal(includedAlertLimit(value, 5), null);
  for (let value = 1; value <= 5; value++) assert.equal(includedAlertLimit(value, 5), value);
  assert.equal(includedAlertLimit(1, 1), 1);
  assert.equal(includedAlertLimit(2, 1), null);
  assert.equal(includedAlertLimit(2, 10), null);
});
test("a write must confirm the exact requested allowance", () => {
  assert.equal(alertLimitConfirmed({ alerts_per_hour: 2, max_alerts_per_hour: 5 }, 2), true);
  for (const data of [null, {}, { alerts_per_hour: 1, max_alerts_per_hour: 5 }, { alerts_per_hour: "2", max_alerts_per_hour: 5 }]) assert.equal(alertLimitConfirmed(data, 2), false);
});

test("Project alert navigation remains owner-only, and notifications use the shared panel stack", () => {
  const sidebar = readFileSync(new URL("../../src/components/dashboard-sidebar.tsx", import.meta.url), "utf8");
  const page = readFileSync(new URL("../../src/app/dashboard/projects/[projectId]/alerts/page.tsx", import.meta.url), "utf8");
  const css = readFileSync(new URL("../../src/styles/console.css", import.meta.url), "utf8");
  assert.match(sidebar,
    /label: "Operations & Support", items: \[[\s\S]*?\.\.\.\(role === "owner" \? \[\s*\{ label: "Alerts & Issues", icon: <Bell \/>, href: route\("\/alerts"\) \},?\s*\] : \[\]\)/,
  );
  assert.match(page, /className="workspace-panels">\s*\{active === "settings" && <FailureAlertSettings[\s\S]*?recoveryKind=\{recovery\.kind\}/);
  assert.match(page, /if \(project\.role !== "owner"\)/);
  assert.match(page, /active === "activity" && activity\?\.status !== 404 && <NotificationActivityCard/);
  assert.match(page, /active === "muted" && mutePage && <MutedAlertIssues/);
  assert.match(css, /\.console-shell \.workspace-panels > \.integration-card \{\s*margin-block: 0;/);
});

test("workspace notification budget supports optional caps and over-limit snapshots", () => {
  const value = { hour_limit: 5, hour_reserved: 7, month_limit: 100, month_reserved: 25,
    hour_start: "2026-11-29T20:00:00+00:00", month_start: "2026-11-01T00:00:00+00:00" };
  assert.equal(parseWorkspaceNotificationBudget(value).hour_reserved, 7);
  assert.equal(parseWorkspaceNotificationBudget({...value, hour_limit: null}).hour_limit, null);
  assert.equal(parseWorkspaceNotificationBudget({...value, hour_limit: 0}).hour_limit, 0);
  for (const bad of [undefined, {}, {...value, hour_reserved: -1}, {...value, month_reserved: 1}, {...value, hour_limit: "5"}, {...value, hour_start: "unknown"}])
    assert.equal(parseWorkspaceNotificationBudget(bad), null);
});

function loadFailureSettings(hooks, fetchImpl) {
  const policySource = readFileSync(new URL("../../src/lib/alert-rule-policy.ts", import.meta.url), "utf8");
  const policyModule = { exports: {} };
  vm.runInNewContext(ts.transpileModule(policySource, { compilerOptions: {
    target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
  } }).outputText, { exports: policyModule.exports, module: policyModule });
  const component = readFileSync(new URL("../../src/components/failure-alert-settings.tsx", import.meta.url), "utf8");
  const result = ts.transpileModule(component, {
    compilerOptions: {
      target: ts.ScriptTarget.ES2022,
      module: ts.ModuleKind.CommonJS,
      jsx: ts.JsxEmit.ReactJSX,
      esModuleInterop: true,
    },
  }).outputText;
  const loaded = { exports: {} };
  vm.runInNewContext(result, {
    exports: loaded.exports,
    module: loaded,
    fetch: fetchImpl,
    require: name => {
      if (name === "react" && hooks) return hooks;
      if (name === "@/lib/alert-allowance") return m.exports;
      if (name === "@/lib/alert-rule-policy") return policyModule.exports;
      if (name === "@/components/recovery-alert-settings") {
        return { RecoveryAlertSettings: () => null, RecoveryAlertUnavailable: () => null };
      }
      if (name === "@/lib/notification-credits") return { parseNotificationCredits: () => null };
      if (name === "@/lib/bounded-backend-read") return {};
      if (name === "react-hot-toast") return { __esModule: true, default: { success() {}, error() {} } };
      if (name === "next/link") return "a";
      return require(name);
    },
  });
  return loaded.exports.FailureAlertSettings;
}

test("the saved hourly limit is rendered as one accessible radio group", () => {
  const React = require("react");
  const { renderToStaticMarkup } = require("react-dom/server");
  const FailureAlertSettings = loadFailureSettings();
  const paid = { tier: "paid", max_alerts_per_hour: 5, recovery: true, recovery_available: false, channels: ["email"], settings_enabled: true };
  const render = initial => renderToStaticMarkup(React.createElement(FailureAlertSettings, {
    projectId: "fixture", channelSettings: React.createElement("button", { type: "button" }, "Connect Webhook"),
    initial: {
      enabled: true, recipient_email: "owner@example.test", max_alerts_per_hour: 5,
      pending_last_24h: 0, suppressed_last_24h: 0, alert_entitlements: paid, ...initial,
    },
  }));
  const html = render({ alerts_per_hour: 3 });
  const group = html.match(/<fieldset[^>]*><legend[^>]*>Included alerts per hour<\/legend>(.*?)<\/fieldset>/)?.[1];
  assert.ok(group);
  const options = [...group.matchAll(/<label[^>]*>(<input[^>]*\/>)([1-5])<\/label>/g)];
  assert.deepEqual(options.map(option => option[2]), ["1", "2", "3", "4", "5"]);
  for (const [, input, value] of options) {
    assert.match(input, /type="radio"/);
    assert.match(input, /name="included-alert-limit-fixture"/);
    assert.match(input, /aria-describedby="included-alert-limit-help"/);
    assert.ok(input.includes('aria-label="' + value + ' per hour"'));
    assert.ok(input.includes('value="' + value + '"'));
    assert.equal(input.includes('checked=""'), value === "3");
  }
  assert.doesNotMatch(group, />Save limit<\/button>/);
  assert.doesNotMatch(render({ enabled: false, alerts_per_hour: 3 }), /Send test email/);
  assert.match(render({ enabled: true, alerts_per_hour: 3 }), /Send test email/);
  assert.doesNotMatch(html, /<select\b/);
  assert.doesNotMatch(render({ alerts_per_hour: undefined }), /type="radio"/);
  const off = render({ enabled: false, alerts_per_hour: 3, alert_entitlements: { ...paid, settings_enabled: false } });
  assert.match(off, /aria-label="Notification channel settings" disabled=""/);
  assert.doesNotMatch(off, /See plans|Send test email/);
  const free = { ...paid, tier: "free", max_alerts_per_hour: 1, recovery: false };
  const freeOn = render({ alerts_per_hour: 1, max_alerts_per_hour: 1, alert_entitlements: free });
  assert.match(freeOn, /Included alerts: 1 per UTC hour/);
  assert.match(freeOn, /See plans/);
  assert.doesNotMatch(freeOn, /type="radio"|Connect Webhook/);
  const unknown = render({ enabled: true, alerts_per_hour: 3, alert_entitlements: undefined });
  assert.match(unknown, /Alert settings could not be confirmed/);
  assert.match(unknown, /aria-label="Notification channel settings" disabled=""/);
  assert.doesNotMatch(unknown, /See plans/);
  const malformedRule = render({ enabled: "false", alerts_per_hour: 3, alert_entitlements: { ...paid, settings_enabled: false } });
  assert.match(malformedRule, /Alert settings could not be confirmed/);
  assert.doesNotMatch(malformedRule, /role="switch" aria-label="Failure alerts"|See plans/);
});

test("rule writes temporarily lock the same channel editor, and both-off keeps it read-only", async () => {
  const React = require("react");
  function find(node, matches) {
    if (!node) return undefined;
    if (Array.isArray(node)) return node.map(child => find(child, matches)).find(Boolean);
    if (!React.isValidElement(node)) return undefined;
    return matches(node) ? node : find(node.props.children, matches);
  }
  for (const recoveryOn of [true, false]) {
    // A minimal hook runner lets us inspect React reconciliation identity across
    // the actual asynchronous rule write without adding a DOM test dependency.
    const memory = [];
    let cursor = 0;
    const hooks = {
      useState(initial) {
        const pos = cursor++;
        if (!(pos in memory)) memory[pos] = initial;
        return [memory[pos], value => { memory[pos] = typeof value === "function" ? value(memory[pos]) : value; }];
      },
      useRef(initial) {
        const pos = cursor++;
        if (!(pos in memory)) memory[pos] = { current: initial };
        return memory[pos];
      },
    };
    let settle;
    const pending = new Promise(resolve => { settle = resolve; });
    const FailureAlertSettings = loadFailureSettings(hooks, () => pending);
    const policy = {
      tier: "paid", max_alerts_per_hour: 5, recovery: true, recovery_available: true,
      channels: ["email", "webhook"], settings_enabled: true,
    };
    const channel = React.createElement("div", null, "Owner's saved webhook choice and open editor");
    const initial = { enabled: true, recipient_email: "owner@example.test", max_alerts_per_hour: 5,
      alerts_per_hour: 2, pending_last_24h: 0, suppressed_last_24h: 0, alert_entitlements: policy };
    const render = () => {
      cursor = 0;
      return FailureAlertSettings({
        projectId: "fixture", initial, channelSettings: channel, recoveryKind: "ready",
        initialRecovery: { enabled: recoveryOn, recipient_email: "owner@example.test", history_gap: false },
      });
    };
    const getGate = tree => find(tree, node => node.type === "fieldset" && node.props["aria-label"] === "Notification channel settings");
    const ready = render();
    const gate = getGate(ready);
    assert.equal(gate.props.disabled, false);
    find(ready, node => node.props["aria-label"] === "Failure alerts").props.onClick();
    const checking = getGate(render());
    assert.equal(checking.props.disabled, true);
    assert.equal(checking.props["data-channel-settings"], "checking");
    assert.equal(checking.key, gate.key);
    assert.equal(checking.props.children, gate.props.children);

    settle({ ok: true, json: async () => ({
      ...initial, enabled: false, alert_entitlements: { ...policy, settings_enabled: recoveryOn },
    }) });
    await new Promise(resolve => setImmediate(resolve));
    const finished = getGate(render());
    assert.equal(finished.key, gate.key);
    assert.equal(finished.props.children, gate.props.children);
    assert.equal(finished.props.disabled, !recoveryOn);
    assert.equal(finished.props["data-channel-settings"], recoveryOn ? "editable" : "read-only");
  }
});
