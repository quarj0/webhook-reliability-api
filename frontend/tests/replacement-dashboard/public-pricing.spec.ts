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

test("source pricing design retains the two sliders and computes conditional Team estimate", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  await page.setViewportSize({width: 390, height: 844});
  await page.goto("/pricing");
  const main = page.getByRole("main");
  await expect(main.getByRole("heading", {name: /Monthly Event/})).toBeVisible();
  await expect(main.getByText("360,000", {exact:true})).toBeVisible();
  await expect(main.getByText("Suggested fit: Flex")).toBeVisible();
  await expect(main.getByText("$44.85 USD", {exact:true})).toBeVisible();
  await expect(main.getByText("$31.94 USD", {exact:true})).toBeVisible();
  await expect(main.getByText("1 period + 5 Flex bundles (if eligible)")).toBeVisible();
  await expect(main.getByRole("slider")).toHaveCount(2);
  await expect(main.getByRole("radio")).toHaveCount(0);
  const base=main.getByRole("slider",{name:"Base events per month"});
  const fanout=main.getByRole("slider",{name:"Fan-out destinations"});
  await expect(base).toHaveAttribute("min","10000");
  await expect(base).toHaveAttribute("max","1000000");
  await base.focus(); await base.press("Home");
  await expect(main.getByText("Suggested fit: Free")).toBeVisible();
  await fanout.focus(); await fanout.press("End");
  await expect(main.getByText("Suggested fit: Flex")).toBeVisible();
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
  await page.setViewportSize({width:1366,height:768});
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(1367);
  await page.getByRole("navigation",{name:"Main navigation"}).getByRole("link",{name:"Pricing",exact:true}).click();
  await expect(page).toHaveURL(/\/#pricing$/);
  await page.getByRole("link",{name:/Open full pricing/}).click();
  await expect(page).toHaveURL(/\/pricing$/);
});

test("source tier matrix and estimator use the same published USD list amounts", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  let catalogRequests=0;
  await page.route("**/api/public-billing-catalog",route=>{catalogRequests++;return route.fulfill({status:503,json:{detail:"Unavailable"}});});
  await page.goto("/pricing");
  const main=page.getByRole("main");
  await expect(main.getByText(/Published estimates: 50,000 free events/)).toContainText("Your workspace confirms current prices and allowances.");
  await expect(main.getByText(/published USD list rates/)).toBeVisible();
  // Candidate amounts are deliberately separate from the current published tier matrix.
  const currentPlans = main.getByRole("region", {name:"Pricing plans"});
  await expect(currentPlans.getByText("$0.00",{exact:true})).toBeVisible();
  await expect(currentPlans.getByText("$2.99",{exact:true})).toBeVisible();
  await expect(currentPlans.getByText("$16.99",{exact:true})).toBeVisible();
  await expect(currentPlans.getByText("25,000 prepaid events",{exact:true})).toBeVisible();
  await expect(currentPlans.getByText("250,000 events / 30 days",{exact:true})).toBeVisible();
  await expect(main.getByText("15 × 25k event credits")).toBeVisible();
  await expect(main.getByTestId("candidate-pricing-explorer")).toContainText("Non-payable proposal");
  expect(catalogRequests).toBe(0);
});


test("allowance FAQ distinguishes accepted delivery from the planned bounded credit buffer", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  await page.goto("/pricing");
  const faq = page.getByText("What happens when my allowance runs out?", {exact:true}).locator("../..");
  await expect(faq).toContainText("Already accepted events continue delivering and retrying");
  await expect(faq).toContainText("upcoming credit buffer");
  await expect(faq).toContainText("up to 24 hours within buffer limits");
  await expect(faq).toContainText("automatically resume when credits are replenished");
  await expect(faq).toContainText("Expired holds are not delivered or charged");
  await expect(faq).toContainText("retryable response");
  await expect(faq).toContainText("No surprise postpaid overages");
  await expect(faq).not.toContainText("New intake pauses");
});
