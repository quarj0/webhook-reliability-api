import { expect, test } from "@playwright/test";
import backendFixture from "../fixtures/continuity_pricing_v2.json" with { type: "json" };
import clientCatalog from "../../src/data/continuity-pricing-v2.json" with { type: "json" };
import {
  candidatePricingCatalog, estimateCandidate, payloadCreditUnits, planningQuote,
  type CandidateInput, type CandidatePlanningRequest,
} from "../../src/lib/continuity-pricing-proposal";

test("draft prices and quotes match every generated Python backend vector @device-independent", () => {
  expect(clientCatalog.catalog).toEqual(backendFixture.catalog);
  expect(candidatePricingCatalog.paymentAvailable).toBe(false);
  expect(backendFixture.vectors).toHaveLength(31);
  for (const { request, quote } of backendFixture.vectors) {
    const result = planningQuote(request as CandidatePlanningRequest);
    expect(result, JSON.stringify(request)).toEqual(quote);
    expect(result.line_items.reduce((sum, row) => sum + row.amount_cents, 0)).toBe(result.amount_cents);
    expect(result.payment_available).toBe(false);
  }
});

test("prospective payload credits and exact Custom configuration reject unsafe or noncatalog values @device-independent", () => {
  for (const [bytes, units] of [[0,1],[65536,1],[65537,2],[131072,2],[131073,3],[196608,3],[196609,4],[262144,4]]) {
    expect(payloadCreditUnits(bytes)).toBe(units);
  }
  for (const bytes of [-1, 0.5, 262145, Number.NaN, Number.MAX_SAFE_INTEGER + 1]) expect(() => payloadCreditUnits(bytes)).toThrow();
  for (const request of [
    { plan: "free", event_units: 50001 },
    { plan: "team", event_units: 10000001 },
    { plan: "team", event_units: 0, workspace_projects: 11 },
    { plan: "flex", event_units: 50000 },
    { plan: "custom", event_units: 1, retention_days: -1 },
    { plan: "custom", event_units: 1, retention_days: 6 },
    { plan: "custom", event_units: 1, retention_days: 7.5 },
    { plan: "custom", event_units: 1, retention_days: 91 },
    { plan: "custom", event_units: 1, retention_days: 361 },
    { plan: "custom", event_units: 1, delivery_capacity_per_second: 51 },
    { plan: "custom", event_units: 1, workspace_projects: 51 },
    { plan: "custom", event_units: NaN },
  ] as CandidatePlanningRequest[]) expect(() => planningQuote(request)).toThrow();

  for (let days = 7; days <= 90; days++) {
    const quote = planningQuote({plan:"custom",event_units:1000000,retention_days:days});
    expect(quote.retention_days).toBe(days);
    expect(quote.amount_cents).toBe(10000);
    expect(quote.line_items.find(line=>line.code==="additional_retention")?.amount_cents).toBe(0);
  }
  const input: CandidateInput = {
    plan: "custom", outboundEvents: 3000000, inboundNotifications: 0, fanoutDestinations: 1,
    outboundPayloadBytes: 65536, inboundPayloadBytes: 65536, flexQuantity: 25000,
    projects: 15, retentionDays: 120, throughputPerSecond: 100,
  };
  expect(estimateCandidate(input)).toMatchObject({ ok: true, units: 3000000, totalCents: 21250 });
  expect(estimateCandidate({ ...input, outboundEvents: 10, fanoutDestinations: 3, outboundPayloadBytes: 65537, inboundNotifications: 10, inboundPayloadBytes: 262144 })).toMatchObject({ ok: true, units: 100 });
  expect(estimateCandidate({ ...input, outboundEvents: 3000000, outboundPayloadBytes: 262144 })).toMatchObject({ ok: false });
  expect(estimateCandidate({ ...input, fanoutDestinations: Number.MAX_SAFE_INTEGER })).toMatchObject({ ok: false });
  expect(estimateCandidate({ ...input, plan: "flex", flexQuantity: 25000 })).toMatchObject({ ok: false });
  expect(estimateCandidate({ ...input, plan: "flex", outboundEvents: 25000, flexQuantity: 25000 })).toMatchObject({ ok: true, totalCents: 500 });
});

test("review-only preview matches approved Custom example, payload metering, and stays non-payable", async ({ page, request }) => {
  const requests: string[] = [];
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    requests.push(url.pathname);
    return url.origin === "http://127.0.0.1:3211" ? route.continue() : route.abort();
  });
  const response = await page.goto("/pricing/proposal", { waitUntil: "domcontentloaded" });
  expect(response?.status()).toBe(200);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Predictable pricing");
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute("content", /noindex/);
  await expect(page.getByText("Not currently available for purchase.")).toBeVisible();
  await expect(page.getByTestId("proposal-total")).toHaveText("$190.00");
  await expect(page.getByLabel("Retention days")).toHaveValue("90");
  for (const days of ["7","8","89","90"]) {
    await page.getByLabel("Retention days").fill(days);
    await expect(page.getByTestId("proposal-total")).toHaveText("$190.00");
  }
  for (const days of ["6","-1","7.5","91","361"]) {
    await page.getByLabel("Retention days").fill(days);
    await expect(page.locator("main").getByRole("alert")).toContainText("whole days");
    await expect(page.getByTestId("proposal-total")).toHaveCount(0);
  }
  await page.getByLabel("Retention days").fill("120");
  await expect(page.getByTestId("proposal-total")).toHaveText("$212.50");
  await expect(page.getByText("Estimated credit units", { exact: true }).locator("..")).toContainText("3,000,000");
  await page.getByLabel("Uncompressed bytes per outbound event").fill("262145");
  await expect(page.locator("main").getByRole("alert")).toContainText("Payload size");
  await page.getByLabel("Uncompressed bytes per outbound event").fill("65536");
  await page.getByLabel("Outbound events per period (including manual replays)").fill("10000");
  await page.getByLabel("Destinations per outbound event").fill("2");
  await page.getByLabel("Uncompressed bytes per outbound event").fill("65537");
  await page.getByLabel("Accepted inbound notifications per period").fill("1000");
  await page.getByLabel("Uncompressed bytes per inbound notification").fill("262144");
  await expect(page.getByText("Estimated credit units", { exact: true }).locator("..")).toContainText("44,000");
  await page.getByRole("button", { name: "Estimate Flex" }).click();
  await expect(page.locator("main").getByRole("alert")).toContainText("selected Flex package");
  await page.getByLabel("Prepaid Flex package").selectOption("100000");
  await expect(page.getByTestId("proposal-total")).toHaveText("$12.50");
  expect(requests.filter(path => /\/api\/.*(?:billing|checkout|quote|payment)/i.test(path))).toEqual([]);
  await expect(page.locator("main").getByRole("button", { name: /buy|checkout|purchase|pay now|subscribe/i })).toHaveCount(0);
  const sitemap = await (await request.get("/sitemap.xml")).text();
  expect(sitemap).not.toContain("/pricing/proposal");
  await page.goto("/pricing");
  await expect(page.getByText("Proposal · review only")).toHaveCount(0);
  await expect(page.locator('a[href="/pricing/proposal"]')).toHaveCount(0);
});

test("proposal is responsive and readable in both system themes", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).origin === "http://127.0.0.1:3211" ? route.continue() : route.abort());
  for (const theme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: theme });
    await page.setViewportSize({ width: 320, height: 844 });
    await page.goto("/pricing/proposal");
    await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
    await expect(page.getByTestId("proposal-total")).toHaveText("$190.00");
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
    await page.getByRole("button", { name: "Estimate Team" }).focus();
    await expect(page.getByRole("button", { name: "Estimate Team" })).toBeFocused();
  }
});
