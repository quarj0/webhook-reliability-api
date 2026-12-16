import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const require = createRequire(import.meta.url);
const source = readFileSync(new URL("../../src/lib/incoming-route-capabilities.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
const m = { exports: {} };
vm.runInNewContext(compiled, { exports: m.exports, module: m, require });
const { sourceRouteMode, routeFields, referenceRoutingAvailable, effectiveIncomingRouting, canonicalGoIngressOrigin, goIngressUrl } = m.exports;
test("routing form matches the selected source contract", () => {
  const legacy = { provider: "custom", routing: "rules" };
  const go = { ...legacy, runtime: "go" };
  const shopify = { ...legacy, provider: "shopify", runtime: "go" };
  assert.equal(sourceRouteMode(legacy), "conditional");
  assert.equal(routeFields(legacy, "order.*", "data.status", "paid").match_value, "paid");
  assert.equal(routeFields(legacy, "order.*", "data.status", ""), null);
  assert.equal(sourceRouteMode(go), "event");
  assert.equal(routeFields(go, "order.*", "data.status", "paid").match_path, "");
  assert.equal(sourceRouteMode(shopify), "shopify");
  assert.equal(routeFields(shopify, "order.*", "", ""), null);
  assert.equal(routeFields(shopify, "shopify.event", "data.status", "paid").match_value, "");
  assert.equal(routeFields({ ...legacy, routing: "reference" }, "*", "", ""), null);
  assert.equal(routeFields({ ...legacy, provider: "unknown" }, "*", "", ""), null);
});


test("Go-managed Stripe, GitHub and Paystack sources cannot select unsupported reference routing", () => {
  for (const provider of ["stripe", "github", "paystack"]) {
    assert.equal(referenceRoutingAvailable(provider, true, false), false);
    assert.equal(referenceRoutingAvailable(provider, false, false), true);
  }
  assert.equal(referenceRoutingAvailable("custom", false, true), false);
  assert.equal(referenceRoutingAvailable("custom", false, false), true);
  assert.equal(referenceRoutingAvailable("shopify", true, false), false);
});

test("Go-managed provider selection cannot submit a stale reference routing state", () => {
  assert.equal(effectiveIncomingRouting("stripe", "reference", true, false), "rules");
  assert.equal(effectiveIncomingRouting("github", "reference", true, false), "rules");
  assert.equal(effectiveIncomingRouting("paystack", "reference", true, false), "rules");
  assert.equal(effectiveIncomingRouting("custom", "reference", true, false), "rules");
  assert.equal(effectiveIncomingRouting("custom", "reference", false, true), "rules");
  assert.equal(effectiveIncomingRouting("custom", "reference", false, false), "reference");
  assert.equal(effectiveIncomingRouting("stripe", "reference", false, false), "reference");
});

test("Go rule-only providers keep the effective default destination selector visible", () => {
  const component = readFileSync(new URL("../../src/components/incoming-manager.tsx", import.meta.url), "utf8");
  assert.match(component, /\{effectiveRouting === "rules" && \(/);
  assert.doesNotMatch(component, /\{routing === "rules" && \(/);
});


test("new provider callbacks use the canonical Go v2 path without a legacy /go prefix", () => {
  assert.equal(canonicalGoIngressOrigin("https://api-dev.hookstride.com/go"), "https://api-dev.hookstride.com");
  assert.equal(canonicalGoIngressOrigin("https://api-dev.hookstride.com/go/"), "https://api-dev.hookstride.com");
  assert.equal(canonicalGoIngressOrigin("https://api-dev.hookstride.com/"), "https://api-dev.hookstride.com");
  assert.equal(goIngressUrl("https://api-dev.hookstride.com/go", "source-1"), "https://api-dev.hookstride.com/ingest/v2/source-1/");
  assert.equal(goIngressUrl(undefined, "source-1"), "");
  assert.equal(goIngressUrl("https://api-dev.hookstride.com", undefined), "");
});

test("frontend callback consumers never generate Django v1 ingress URLs", () => {
  for (const path of [
    "../../src/components/incoming-manager.tsx",
    "../../src/components/incoming-test-guide.tsx",
    "../../src/components/connection-wizard.tsx",
  ]) {
    const component = readFileSync(new URL(path, import.meta.url), "utf8");
    assert.doesNotMatch(component, /\/ingest\/v1\//, path);
  }
  const manager = readFileSync(new URL("../../src/components/incoming-manager.tsx", import.meta.url), "utf8");
  const guide = readFileSync(new URL("../../src/components/incoming-test-guide.tsx", import.meta.url), "utf8");
  const wizard = readFileSync(new URL("../../src/components/connection-wizard.tsx", import.meta.url), "utf8");
  assert.match(manager, /goIngressUrl\(source\.ingest_origin, source\.id\)/);
  assert.match(guide, /goIngressUrl\(ingestOrigin \|\| source\.ingest_origin, source\.id\)/);
  assert.match(wizard, /goIngressUrl\(origin, created\.source\.id\)/);
});
