import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import React from "react";
import ts from "typescript";

const require = createRequire(import.meta.url);
const src = path => readFileSync(new URL("../../src/" + path, import.meta.url), "utf8");
function load(path, tail = "", deps = {}, globals = {}) {
  const result = ts.transpileModule(src(path) + tail, {
    fileName: path, reportDiagnostics: true, compilerOptions: {
      target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true,
    },
  });
  assert.equal(result.diagnostics.length, 0);
  const mod = { exports: {} };
  vm.runInNewContext(result.outputText, {
    exports: mod.exports, module: mod, require: name => deps[name] ?? require(name), ...globals,
  });
  return mod.exports;
}
const library = load("lib/notification-channels.ts");
const channels = (...enabled) => ({ channels: ["email", "webhook", "slack", "discord", "teams", "pagerduty"].map(kind => ({
  kind, eligible: true, configured: true, enabled: enabled.includes(kind),
})) });
function find(node, match) {
  if (Array.isArray(node)) return node.map(child => find(child, match)).find(Boolean);
  if (!React.isValidElement(node)) return undefined;
  return match(node) ? node : find(node.props.children, match);
}
const toggle = (tree, label) =>
  find(tree, node => node.props.role === "switch" && node.props["aria-label"] === label + " notifications");
const flush = () => new Promise(resolve => setImmediate(resolve));

test("an older whole snapshot cannot overwrite independently confirmed channels", () => {
  let state = channels("email");
  state = library.mergeConfirmedChannel(state, channels("email", "webhook"), "webhook");
  state = library.mergeConfirmedChannel(state, channels("email", "slack"), "slack");
  assert.equal(state.channels.find(row => row.kind === "webhook").enabled, true);
  assert.equal(state.channels.find(row => row.kind === "slack").enabled, true);
  assert.equal(state.channels.find(row => row.kind === "email").enabled, true);
});

test("concurrent channel writes complete independently; a failed row does not lock or change its siblings", async () => {
  const memory = [];
  let cursor = 0;
  const hooks = {
    useState(initial) {
      const pos = cursor++;
      if (!(pos in memory)) memory[pos] = typeof initial === "function" ? initial() : initial;
      return [memory[pos], value => { memory[pos] = typeof value === "function" ? value(memory[pos]) : value; }];
    },
    useRef(initial) {
      const pos = cursor++;
      if (!(pos in memory)) memory[pos] = { current: initial };
      return memory[pos];
    },
    useEffect() {},
  };
  const sent = [];
  const mockIcon = () => null;
  const { ChannelSettings } = load("components/multi-notification-channel-settings.tsx", "\nexport { ChannelSettings };", {
    react: hooks, "lucide-react": { Hash: mockIcon, Mail: mockIcon, Webhook: mockIcon },
    "react-hot-toast": { __esModule: true, default: { error() {}, success() {} } },
    "@/lib/bounded-backend-read": { boundedBackendRead: async send => send(undefined) },
    "@/lib/notification-channels": library,
  }, { fetch: (url, options) => new Promise(resolve => {
    sent.push({ url, method: options.method, body: options.body, resolve });
  }) });
  const render = () => {
    cursor = 0;
    return ChannelSettings({ root: "/alerts/channels", initial: channels("email") });
  };
  const click = label => toggle(render(), label).props.onClick({ currentTarget: null });
  click("Slack");
  assert.equal(toggle(render(), "Slack").props.disabled, true);
  assert.equal(toggle(render(), "Webhook").props.disabled, false);
  click("Webhook");
  assert.deepEqual(sent.map(({ url, method, body }) => [url, method, body]), [
    ["/alerts/channels/slack", "PATCH", '{"enabled":true}'],
    ["/alerts/channels/webhook", "PATCH", '{"enabled":true}'],
  ]);
  sent[1].resolve({ ok: true, data: channels("email", "webhook") });
  await flush();
  assert.equal(toggle(render(), "Webhook").props["aria-checked"], true);
  sent[0].resolve({ ok: true, data: channels("email", "slack") });
  await flush();
  assert.equal(toggle(render(), "Webhook").props["aria-checked"], true);
  assert.equal(toggle(render(), "Slack").props["aria-checked"], true);
  click("Slack");
  sent[2].resolve({ ok: false, status: 500 });
  await flush();
  assert.equal(toggle(render(), "Slack").props.disabled, true);
  assert.equal(toggle(render(), "Webhook").props["aria-checked"], true);
  assert.equal(toggle(render(), "Webhook").props.disabled, false);
});

test("explicit legacy fallback is read-only and cannot present a mutually exclusive channel switch", () => {
  const legacy = src("components/notification-channel-settings.tsx");
  assert.match(legacy, /Existing settings are read-only/);
  assert.doesNotMatch(legacy, /method:|fetch\(|<form|role="switch"/);
});
