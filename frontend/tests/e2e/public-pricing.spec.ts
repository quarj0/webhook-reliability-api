import { expect, test } from "@playwright/test";
import { estimatePublicPricing } from "../../src/lib/public-pricing-estimator";

test("pricing uses integer bundles and one period, not multiple Team periods", () => {
  expect(estimatePublicPricing(0, 1)).toMatchObject({ billableEvents: 0, recommended: "Free", flexBundles: 1 });
  expect(estimatePublicPricing(50_000, 1)).toMatchObject({ recommended: "Free", billableEvents: 50_000 });
  expect(estimatePublicPricing(50_000, 4)).toMatchObject({ recommended: "Team", flexBundles: 8 });
  expect(estimatePublicPricing(0, 4)).toMatchObject({ recommended: "Flex", flexCents: 299 });
  expect(estimatePublicPricing(50_001, 1)).toMatchObject({ recommended: "Flex", flexBundles: 3, flexCents: 897 });
  expect(estimatePublicPricing(250_000, 1)).toMatchObject({ recommended: "Team", teamExtraBundles: 0, teamPlusFlexCents: 1699 });
  expect(estimatePublicPricing(250_001, 1)).toMatchObject({ recommended: "Flex", teamExtraBundles: 1, teamPlusFlexCents: 1998 });
  expect(estimatePublicPricing(180_000, 2)).toMatchObject({ billableEvents: 360_000, flexBundles: 15, flexCents: 4485, teamExtraBundles: 5, teamPlusFlexCents: 3194 });
  expect(estimatePublicPricing(180_000, 2, true)).toMatchObject({ billableEvents: 180_000, flexBundles: 8, recommended: "Team" });
  expect(estimatePublicPricing(1_000_000, 8)).toMatchObject({ billableEvents: 8_000_000, flexBundles: 320, teamExtraBundles: 310 });
});

test("public pricing controls, conditional Team estimate and mobile fit", async ({ page }) => {
  await page.route("**/*", (route) => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  await page.setViewportSize({width: 390, height: 844});
  await page.goto("/pricing");
  await expect(page.getByRole("heading", {name: /Monthly Event/})).toBeVisible();
  await expect(page.getByText("360,000", {exact:true})).toBeVisible();
  await expect(page.getByText("Suggested fit: Flex")).toBeVisible();
  await expect(page.getByText("1 Team period + 5 eligible Flex bundle(s)")).toBeVisible();
  await expect(page.getByText("Team alone does not cover this usage.", {exact:false})).toBeVisible();
  await expect(page.getByText("All payments are charged in GHS.")).toBeVisible();
  await expect(page.getByText(/not a checkout quote/)).toBeVisible();
  await page.getByRole("radio", {name: "Accepted incoming notifications"}).check();
  await expect(page.getByText("Suggested fit: Team")).toBeVisible();
  await expect(page.getByText("180,000", {exact:true})).toHaveCount(2);
  await page.getByRole("radio", {name: "Outbound events"}).check();
  const base=page.getByRole("slider",{name:"Base events per 30 days"});
  const fanout=page.getByRole("slider",{name:"Fan-out destinations"});
  await base.focus(); await base.press("Home");
  await expect(page.getByText("Suggested fit: Free")).toBeVisible();
  await fanout.focus(); await fanout.press("End");
  await expect(page.getByText("Suggested fit: Flex")).toBeVisible();
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
  await (async()=>{const desktop=page.getByRole("navigation",{name:"Main navigation"});if(await desktop.isVisible()) await desktop.getByRole("link",{name:"Pricing",exact:true}).click();else {await page.locator(".public-mobile-nav summary").click();await page.getByRole("navigation",{name:"Mobile navigation"}).getByRole("link",{name:"Pricing",exact:true}).click();}})();
  await expect(page).toHaveURL(/\/pricing$/);
});

test("verified catalog quantities replace list estimate and outage is labelled", async ({ page }) => {
  await page.route("**/*", (route) => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  await page.route("**/api/public-billing-catalog", route => route.fulfill({ json: {
    schema_version:1, currency:"GHS",
    free:{monthly_event_quota:20_000}, flex:{credits_per_purchase:10_000,amount_minor:3500},
    team:{monthly_event_quota:100_000,period_days:30,amount_minor:15000},
  }}));
  await page.goto("/pricing");
  await expect(page.getByText(/Current public catalog/)).toBeVisible();
  await expect(page.getByText("20,000 events / month",{exact:true})).toBeVisible();
  await expect(page.getByText("36 × 10,000 event credits")).toBeVisible();
  await expect(page.getByText("1 Team period + 26 eligible Flex bundle(s)")).toBeVisible();
  await page.unroute("**/api/public-billing-catalog");
  await page.route("**/api/public-billing-catalog", route=>route.fulfill({ status:503,json:{detail:"Unavailable"} }));
  await page.reload();
  await expect(page.getByText(/Public catalog unavailable: published USD list estimates only/)).toBeVisible();
  await expect(page.getByText("15 × 25,000 event credits")).toBeVisible();
});
