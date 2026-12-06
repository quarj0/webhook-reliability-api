import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import ts from "typescript";

const source = readFileSync(new URL("../../src/lib/public-billing-catalog.ts", import.meta.url), "utf8");
const js = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 },
}).outputText;
const { parsePublicBillingCatalog } = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));

const legacy = {
  schema_version: 1,
  currency: "GHS",
  free: { monthly_event_quota: 1_000 },
  team: { amount_minor: 9_900, monthly_event_quota: 100_000, period_days: 30 },
  flex: { amount_minor: 3_000, credits_per_purchase: 10_000 },
};
const revised = {
  ...legacy,
  free: { monthly_event_quota: 50_000 },
  team: { amount_minor: 19_900, monthly_event_quota: 250_000, period_days: 30 },
  flex: { amount_minor: 3_000, credits_per_purchase: 25_000 },
};

test("public catalog uses one authoritative response and projects only approved fields", () => {
  assert.deepEqual(parsePublicBillingCatalog(legacy), legacy);
  assert.deepEqual(parsePublicBillingCatalog({
    ...revised,
    debug: "do not serialize",
    team: { ...revised.team, privateField: "do not serialize" },
  }), revised);
});

test("unsupported or malformed public catalogs never produce partial prices", () => {
  for (const payload of [
    null, [], { ...legacy, schema_version: 2 }, { ...legacy, currency: "EUR" },
    { ...legacy, free: { monthly_event_quota: 0 } },
    { ...legacy, team: { ...legacy.team, amount_minor: "9900" } },
    { ...legacy, team: { ...legacy.team, period_days: 28 } },
    { ...legacy, flex: { credits_per_purchase: 10_000 } },
    { ...legacy, flex: { ...legacy.flex, amount_minor: -3000 } },
  ]) assert.equal(parsePublicBillingCatalog(payload), null);
});

test("public pricing relay is fixed, uncached, and separate from signed-in quote", () => {
  const relay = readFileSync(new URL("../../src/app/api/public-billing-catalog/route.ts", import.meta.url), "utf8");
  const backend = readFileSync(new URL("../../src/lib/backend.ts", import.meta.url), "utf8");
  const billing = readFileSync(new URL("../../src/components/billing-manager.tsx", import.meta.url), "utf8");
  assert.match(relay, /"Cache-Control": "no-store"/);
  assert.match(relay, /status: 503/);
  assert.match(backend, /new URL\("\/api\/v1\/billing\/catalog\/", origin\(\)\)/);
  assert.match(backend, /redirect: "error"/);
  assert.doesNotMatch(billing, /(?:parse|fetch)PublicBillingCatalog|\/api\/public-billing-catalog/);
});
