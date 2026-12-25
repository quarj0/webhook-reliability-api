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

test("source pricing design retains the capacity estimator and remains responsive", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  await page.setViewportSize({width: 390, height: 844});
  await page.goto("/pricing");
  const main = page.getByRole("main");
  await expect(main.getByRole("heading", {name: "Predictable webhook pricing with zero surprise overages."})).toBeVisible();
  await expect(main.getByRole("heading", {name: "Monthly Credit & Capacity Estimator"})).toBeVisible();
  await expect(main.getByText("50,000 credits / month", {exact:true}).first()).toBeVisible();
  await expect(main.getByText("$35",{exact:true}).first()).toBeVisible();
  await expect(main.getByText("From $100",{exact:true}).first()).toBeVisible();
  await expect(main.getByRole("slider")).toHaveCount(4);
  await expect(main.getByRole("radio")).toHaveCount(0);
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
  await page.setViewportSize({width:1366,height:768});
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(1367);
});

test("source tier matrix and estimator present advisory USD previews", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  let catalogRequests=0;
  await page.route("**/api/public-billing-catalog",route=>{catalogRequests++;return route.fulfill({status:503,json:{detail:"Unavailable"}});});
  await page.goto("/pricing");
  const main=page.getByRole("main");
  await expect(main.getByText("50,000 credits / month",{exact:true}).first()).toBeVisible();
  await expect(main.getByText("$5",{exact:true}).first()).toBeVisible();
  await expect(main.getByText("$35",{exact:true}).first()).toBeVisible();
  await expect(main.getByText("From $100",{exact:true}).first()).toBeVisible();
  await expect(main.getByText("25,000 credits / pack",{exact:true}).first()).toBeVisible();
  await expect(main.getByText("250,000 credits / 30 days",{exact:true}).first()).toBeVisible();
  await expect(main.getByText(/advisory quotes/i).first()).toBeVisible();
  expect(catalogRequests).toBe(0);
});

test("pricing estimates expose every Custom configuration and homepage anchors", async ({ page }) => {
  await page.goto("/");
  const cards = page.locator("#plan-comparison");
  for (const anchor of ["flex-packs", "team-calculator", "custom-configurator"]) {
    await expect(cards.locator(`a[href="/pricing#${anchor}"]`)).toBeVisible();
  }
  await page.goto("/pricing#custom-configurator");
  for (const anchor of ["flex-packs", "team-calculator", "custom-configurator"]) {
    await expect(page.locator("#" + anchor)).toBeVisible();
  }
  const sliders = page.getByRole("slider");
  await expect(sliders).toHaveCount(4);
  // 3M credits, 15 projects, 120 days and 100/s: the agreed $212.50 quote.
  await sliders.nth(0).press("Home");
  for (let step = 0; step < 11; step++) await sliders.nth(0).press("ArrowRight");
  await expect(page.locator("#custom-configurator")).toContainText("$212.50 USD");
  await sliders.nth(1).press("Home");
  await expect(sliders.nth(1)).toHaveAttribute("aria-valuetext", "7 days");
  await expect(page.locator("#custom-configurator")).toContainText("$190.00 USD");
  await sliders.nth(2).press("Home");
  await expect(page.locator("#custom-configurator")).toContainText("$180.00 USD");
  await expect(page.locator("#custom-configurator")).toContainText("10 projects");
});
