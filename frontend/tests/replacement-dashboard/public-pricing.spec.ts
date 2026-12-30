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

const example = { schema_version:1, currency:"GHS", free:{monthly_event_quota:1234}, flex:{credits_per_purchase:8000,amount_minor:3100}, team:{monthly_event_quota:99999,amount_minor:8812,period_days:30} };

test("real catalog only, failed and malformed lookups never show preview terms", async ({page})=>{
  await page.route("**/api/display-currency",route=>route.fulfill({json:{rates:{USD:0.1,EUR:0.09,updatedAt:new Date().toISOString()}}}));
  let count=0;
  await page.route("**/api/public-billing-catalog", route=>{
    count++;
    return route.fulfill({status:count===1?503:200,json:count===2?{...example,currency:"USD"}:example});
  });
  await page.goto("/pricing");
  for(let i=0;i<2;i++){
    await expect(page.getByText(/Current prices are unavailable/)).toBeVisible();
    await expect(page.getByText("$35",{exact:true})).toHaveCount(0);
    await page.getByRole("button",{name:"Try again"}).click();
    await expect.poll(()=>count).toBe(i+2);
  }
  for(const path of ["/pricing","/billing","/"]){
    if(path!=="/pricing") await page.goto(path);
    const cards=page.locator("#plan-comparison");
    await expect(cards).not.toContainText("GHS");
    for(const value of ["USD 8.81","1,234 events per month","USD 3.10","8,000 credits per purchase","99,999 events per 30 days"]) await expect(cards).toContainText(value);
    await expect(page.locator("[data-pricing-tier]")).toHaveCount(0);
  }
});

test.describe("development preview",()=>{
test.beforeEach(async({page})=>{
  await page.route("**/api/public-billing-catalog",route=>route.fulfill({json:{...example,display_basis:"dev-usd-sandbox"}}));
});

test("source pricing design retains the capacity estimator and remains responsive", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.fallback() : route.abort());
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

test("plan capacity panels and actions align in each responsive row", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.fallback() : route.abort());
  for (const theme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: theme });
    for (const width of [1366, 1024, 768, 390, 320]) {
      await page.setViewportSize({ width, height: 768 });
      await page.goto("/pricing");
      const cards = page.locator("[data-pricing-tier]");
      await expect(cards).toHaveCount(4);
      const layout = await cards.evaluateAll(nodes => nodes.map(node => {
        const card = node.getBoundingClientRect();
        const panel = node.querySelector("[data-included-capacity]")!.getBoundingClientRect();
        const cta = node.querySelector("[data-pricing-cta]")!.getBoundingClientRect();
        const features = node.children[2].getBoundingClientRect();
        return { top: card.top, bottom: card.bottom, height: card.height, panelTop: panel.top, panelBottom: panel.bottom, actionTop: cta.top, actionBottom: cta.bottom, featuresBottom: features.bottom, width: card.width, scrollWidth: node.scrollWidth, clientWidth: node.clientWidth };
      }));
      const rowSize = width >= 1280 ? 4 : width >= 768 ? 2 : 1;
      for (let i = 0; i < layout.length; i += rowSize) {
        const row = layout.slice(i, i + rowSize);
        for (const card of row) {
          expect(Math.abs(card.panelTop - row[0].panelTop)).toBeLessThan(1);
          expect(Math.abs(card.panelBottom - row[0].panelBottom)).toBeLessThan(1);
          expect(Math.abs(card.actionTop - row[0].actionTop)).toBeLessThan(1);
          expect(Math.abs(card.bottom - row[0].bottom)).toBeLessThan(1);
          expect(card.panelTop).toBeGreaterThan(card.featuresBottom);
          expect(card.actionTop).toBeGreaterThan(card.panelBottom);
          expect(card.scrollWidth).toBeLessThanOrEqual(card.clientWidth + 1);
        }
      }
      // Original 1366px view was 713px tall. Require a real reduction.
      if (width === 1366) {
        console.log("compact plan card height", theme, Math.round(layout[0].height));
        expect(layout[0].height).toBeLessThan(700);
      }
      for (const card of await cards.all()) {
        await expect(card.locator("[data-included-capacity] li")).toHaveCount(4);
        await expect(card.locator("[data-pricing-cta]")).toBeVisible();
      }
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 2);
    }
  }
});


test("rollover is limited to eligible active Flex packs, not included paid-period allowance", async ({ page }) => {
  await page.goto("/pricing");
  const flex = page.locator('[data-pricing-tier="flex"]');
  const team = page.locator('[data-pricing-tier="team"]');
  const custom = page.locator('[data-pricing-tier="custom"]');
  await expect(flex).toContainText("Unused active credits carry forward");
  await expect(team).toContainText("No allowance rollover");
  await expect(custom).toContainText("No rollover of included period credits");
  await expect(page.getByText("Only unused active Flex prepaid pack credits carry forward while eligible.", { exact: false })).toBeVisible();
  await page.goto("/billing-policy");
  await expect(page.getByText("Separately purchased eligible Flex credits retain their original terms", { exact: false })).toBeVisible();
  await expect(page.getByText("Standard Custom included monthly allowances do not accumulate across billing periods.", { exact: false })).toBeVisible();
});


test("each tier shows workspace intake and omits uncapped resources", async ({ page }) => {
  await page.goto("/pricing");
  const cards = page.locator("[data-pricing-tier]");
  await expect(cards).toHaveCount(4);
  await expect(page.getByText(/Projects share the limit.*lower request limits/)).toBeVisible();
  for (const [tier, rate] of Object.entries({free:10, flex:50, team:100, custom:200})) {
    const card = page.locator(`[data-pricing-tier="${tier}"]`);
    await expect(card.locator("[data-included-capacity] li").first()).toHaveText(`API · up to ${rate} events/s`);
    await expect(card.getByText(/Unlimited (API keys|incoming sources)/i)).toHaveCount(0);
    await expect(card.getByText(/\b(?:2|5|15) active sources\b|\b(?:5|25|100) custom routes\b|Configurable sources & routes/)).toHaveCount(0);
  }
  await page.goto("/billing-policy");
  await expect(page.getByText(/Incoming source connections and routing rules are subject to applicable plan limits/)).toBeVisible();
  await expect(page.getByText(/accepted traffic, payload, verification and abuse controls remain in effect/)).toBeVisible();
});

});
