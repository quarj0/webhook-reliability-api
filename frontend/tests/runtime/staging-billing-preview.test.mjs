import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import ts from "typescript";

const source = readFileSync(new URL("../../src/lib/staging-billing-preview.ts", import.meta.url), "utf8");
const js = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 },
}).outputText;
const { visibleStagingBillingPreview } = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));
const host = "hookstride-dev.quarjoba.workers.dev";
const backend = "https://api-dev.hookstride.com";
const payload = {
  mode: "preview_only", default_event_quota: 50_000, offers: {
    team: { currency: "GHS", billing_kind: "period", amount_minor: 19_900, monthly_event_quota: 250_000 },
    flex: { currency: "GHS", billing_kind: "credits", amount_minor: 3_000, credits_per_purchase: 25_000 },
  },
};

test("reads the staging contract without giving preview offers a quote identity", () => {
  const display = visibleStagingBillingPreview(payload, host, backend + "/");
  assert.deepEqual(display, { freeUnits: 50_000, teamMinor: 19_900, teamUnits: 250_000, flexMinor: 3_000, flexCredits: 25_000 });
  assert.equal(visibleStagingBillingPreview({ ...payload, default_event_quota: 80_000 }, host, backend).freeUnits, 80_000);
});

test("the preview is absent for active, malformed, mixed or production configurations", () => {
  for (const input of [
    undefined, null, { ...payload, mode: "active" }, { ...payload, default_event_quota: 1.5 },
    { ...payload, offers: { ...payload.offers, team: { ...payload.offers.team, currency: "EUR" } } },
    { ...payload, offers: { ...payload.offers, flex: { ...payload.offers.flex, credits_per_purchase: 0 } } },
  ]) assert.equal(visibleStagingBillingPreview(input, host, backend), null);
  for (const frontend of ["hookstride.com", "example.com", null]) {
    assert.equal(visibleStagingBillingPreview(payload, frontend, backend), null);
  }
  for (const origin of ["https://api.hookstride.com", backend + ".example.com", undefined]) {
    assert.equal(visibleStagingBillingPreview(payload, host, origin), null);
  }
});

test("checkout receives only the active catalog, not the preview projection", () => {
  const billingPage = readFileSync(new URL("../../src/app/dashboard/projects/[projectId]/billing/page.tsx", import.meta.url), "utf8");
  assert.match(billingPage, /const \{ staging_catalog_preview: rawPreview, \.\.\.activeBilling \} = billing/);
  assert.ok(billingPage.includes("initial={activeBilling}"));
  const panel = billingPage.slice(billingPage.indexOf("{preview &&"), billingPage.indexOf("<BillingManager"));
  assert.ok(panel.includes("Dev preview only. These offers are not available at checkout."));
  assert.match(panel, /href=\{PLAN_COMPARISON_HREF\}[^>]*>View plan benefits and limits<\/Link>/);
  assert.ok(panel.includes("Checkout still uses the active offers below. Existing purchases are unchanged."));
  assert.doesNotMatch(panel, /<button|<form|onClick|onSubmit/);
  const shared = readFileSync(new URL("../../src/lib/standard-billing-offers.ts", import.meta.url), "utf8");
  assert.match(shared, /PLAN_COMPARISON_ID = "plan-comparison"/);
  assert.match(shared, /PLAN_COMPARISON_HREF = "\/#" \+ PLAN_COMPARISON_ID/);
});
