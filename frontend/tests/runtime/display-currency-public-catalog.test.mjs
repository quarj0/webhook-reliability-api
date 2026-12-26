import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import ts from "typescript";

const source = readFileSync(new URL("../../src/lib/public-billing-catalog.ts", import.meta.url), "utf8");
const js = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 },
}).outputText;
const { DEV_PRICING_HOST, DEV_USD_LIST_CENTS, parsePublicBillingCatalog, requestsDevUsdList } = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));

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
  assert.match(backend, /new URL\("\/control\/v2\/billing\/catalog\/", origin\(\)\)/);
  assert.match(backend, /redirect: "manual"/);
  assert.doesNotMatch(billing, /(?:parse|fetch)PublicBillingCatalog|\/api\/public-billing-catalog/);
});

test("catalog route works with the deployed Workers redirect support and never follows Location", async () => {
  const readModule = (file, imports, globals = {}) => {
    const source = readFileSync(new URL(file, import.meta.url), "utf8");
    const js = ts.transpileModule(source, {
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
    }).outputText;
    const exports = {};
    const load = (name) => {
      if (!(name in imports)) throw new Error("Unexpected import: " + name);
      return imports[name];
    };
    new Function("require", "exports", ...Object.keys(globals), js)(load, exports, ...Object.values(globals));
    return exports;
  };
  const calls = [];
  const logs = [];
  const cases = [
    [200, "application/json; charset=utf-8", JSON.stringify({ ...revised, privateField: "never expose" }), true],
    [301, "application/json", JSON.stringify(revised), false],
    [307, "application/json", JSON.stringify(revised), false],
    [403, "text/html", "edge block with private metadata", false],
    [404, "application/json", JSON.stringify({ detail: "v2 not commissioned" }), false],
    [200, "text/html", JSON.stringify(revised), false],
    [200, "application/json", "malformed or truncated upstream body", false],
    [200, "application/json", JSON.stringify({ ...revised, currency: "USD" }), false],
    [200, "application/json", JSON.stringify(revised), true, "https://" + DEV_PRICING_HOST],
    [200, "application/json", JSON.stringify({ ...revised, display_basis: "dev-usd-sandbox" }), true, "https://hookstride.com"],
    [200, "application/json", JSON.stringify(revised), true, "https://" + DEV_PRICING_HOST + ".example"],
  ];
  const built = readModule("../../src/lib/backend.ts", { "server-only": {} }, {
    process: { env: { NODE_ENV: "production", HOOKSTRIDE_BACKEND_ORIGIN: "https://backend.example" } },
    fetch: async (url, options) => {
      // Mirrors a Worker with compatibility before 2026-12-22 and no feature flag.
      if (options.redirect !== "manual" && options.redirect !== "follow") {
        throw new TypeError("Unsupported redirect mode");
      }
      calls.push({ url: String(url), options });
      const [status, contentType, body] = cases[calls.length - 1];
      const headers = { "Content-Type": contentType };
      if (status >= 300 && status < 400) {
        headers.Location = "https://must-not-follow.example/catalog";
        if (options.redirect === "follow") return Response.json(revised);
      }
      return new Response(body, { status, headers });
    },
  });
  const route = readModule("../../src/app/api/public-billing-catalog/route.ts", {
    "@/lib/backend": built,
    "@/lib/public-billing-catalog": { DEV_PRICING_HOST, parsePublicBillingCatalog },
  }, { console: { warn: (...args) => logs.push(args) } });
  for (const [index, [, , , ok, origin]] of cases.entries()) {
    const response = await route.GET(origin ? new Request(origin + "/api/public-billing-catalog") : undefined);
    assert.equal(response.status, ok ? 200 : 503);
    assert.equal(response.headers.get("Cache-Control"), "no-store");
    assert.equal(response.headers.get("Location"), null);
    const value = await response.json();
    const expected = !ok ? { detail: "Public pricing is unavailable." }
      : origin === "https://" + DEV_PRICING_HOST ? { ...revised, display_basis: "dev-usd-sandbox" } : revised;
    assert.deepEqual(value, expected);
    assert.equal(requestsDevUsdList(value), origin === "https://" + DEV_PRICING_HOST);
    assert.equal(calls.length, index + 1, "exactly one fixed-origin fetch");
    const { url, options } = calls[index];
    assert.equal(url, "https://backend.example/control/v2/billing/catalog/");
    assert.equal(options.method, "GET");
    assert.equal(options.cache, "no-store");
    assert.equal(options.redirect, "manual");
    assert.deepEqual(options.headers, { Accept: "application/json" });
    assert.ok(options.signal instanceof AbortSignal);
  }
  assert.deepEqual(logs.map(([, reason]) => reason), [
    "upstream_status", "upstream_status", "upstream_status", "upstream_status", "upstream_content_type",
    "upstream_fetch_or_decode", "upstream_schema",
  ]);
});

test("dev public USD list mirrors the reviewed sandbox starting prices", () => {
  assert.deepEqual(DEV_USD_LIST_CENTS, { flex: 299, team: 1699 });
});
