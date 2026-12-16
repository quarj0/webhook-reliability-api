import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

const src = readFileSync(new URL("../../src/lib/notification-channels.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(src, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText;
const mod = { exports: {} };
vm.runInNewContext(compiled, { exports: mod.exports, module: mod, URL });
const { channelKinds, parseChannels, parseChannelSwitch, parseMultiChannelCredentials } = mod.exports;

const rows = channelKinds.map(kind => ({
  kind, eligible: true, configured: kind === "email" || kind === "slack", enabled: kind === "email" || kind === "slack",
}));

test("a modern alert snapshot contains all six independently enabled channels and projects only safe fields", () => {
  const wire = rows.map(row => row.kind === "slack" ? { ...row, eligible: false, url: "not returned" } : row);
  const snapshot = parseChannels({ channels: wire.toReversed() });
  assert.equal(snapshot.channels.map(row => row.kind).join(","), "email,webhook,slack,discord,teams,pagerduty");
  assert.equal(snapshot.channels.filter(row => row.enabled).map(row => row.kind).join(","), "email,slack");
  assert.equal(snapshot.channels[2].eligible, false);
  assert.equal(Object.hasOwn(snapshot.channels[2], "url"), false);
  for (const corrupt of [
    { channels: rows.slice(1) },
    { channels: [...rows.slice(0, -1), rows[0]] },
    { channels: rows.map(row => row.kind === "teams" ? { ...row, enabled: "true" } : row) },
    { channels: rows.map(row => row.kind === "discord" ? { ...row, enabled: true } : row) },
    { channels: rows.map(row => row.kind === "email" ? { ...row, enabled: false, configured: false } : row) },
  ]) assert.equal(parseChannels(corrupt), null);
  assert.equal(parseChannels({ available: ["email"], selected: "email", configured: false, active: true }), null);
});

test("typed configuration is separate from switch writes and accepts the signed Teams URL intact", () => {
  assert.equal(parseChannelSwitch({ enabled: false })?.enabled, false);
  assert.equal(parseChannelSwitch({ enabled: true, url: "https://example.test" }), null);
  assert.equal(parseChannelSwitch({ enabled: "true" }), null);
  const signedUrl = "https://example.environment.api.powerplatform.com/powerautomate/automations/direct/workflows/test/triggers/manual/paths/invoke?api-version=1&sig=test";
  assert.equal(parseMultiChannelCredentials("teams", { url: signedUrl })?.url, signedUrl);
  assert.equal(parseMultiChannelCredentials("teams", { url: signedUrl + "#fragment" }), null);
  assert.equal(parseMultiChannelCredentials("slack", { url: "https://example.test/hook?extra=1" }), null);
  assert.equal(parseMultiChannelCredentials("email", { url: "https://example.test" }), null);
  assert.equal(parseMultiChannelCredentials("discord", { url: "http://example.test/hook" }), null);
  assert.equal(parseMultiChannelCredentials("webhook", { url: "https://example.test/hook", secret: "short" }), null);
  assert.equal(parseMultiChannelCredentials("pagerduty", { routing_key: "A".repeat(31) }), null);
  assert.equal(parseMultiChannelCredentials("pagerduty", { routing_key: "A".repeat(32) })?.routing_key, "A".repeat(32));
});

test("off channels expose no editor until setup is requested and enabling is confirmed", () => {
  const component = readFileSync(new URL("../../src/components/multi-notification-channel-settings.tsx", import.meta.url), "utf8");
  assert.match(component, /row\.eligible && row\.enabled && kind !== "email"/);
  assert.match(component, /editing === kind && \(/);
  assert.match(component, /Save and turn on/);
  assert.match(component, /enabledSnapshot\.channels\.find/);
});
