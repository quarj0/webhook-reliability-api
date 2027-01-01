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

test("source tier matrix and estimator show plan pricing without development notices", async ({ page }) => {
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
  await expect(main.getByText(/planned pricing|advisory quotes|current offers and available features/i)).toHaveCount(0);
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

test("plan capacity panels and actions align in each responsive row", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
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
    await expect(card.locator("[data-included-capacity] li").first()).toHaveText(`up to ${rate} events/s`);
    await expect(card.getByText(/Unlimited (API keys|incoming sources)/i)).toHaveCount(0);
    await expect(card.getByText(/\b(?:2|5|15) active sources\b|\b(?:5|25|100) custom routes\b|Configurable sources & routes/)).toHaveCount(0);
  }
  await page.goto("/billing-policy");
  await expect(page.getByText(/Incoming source connections carry no commercial count cap/)).toBeVisible();
  await expect(page.getByText(/accepted traffic, payload, verification and abuse controls remain in effect/)).toBeVisible();
});

test("high-volume examples show demand without changing the standard estimates", async ({page}) => {
  await page.goto("/pricing");
  const panel = page.getByRole("region", {name:"High-volume planning"});
  const standard = page.locator("#custom-configurator");
  const before = await standard.innerText();
  await expect(panel).toContainText("38.58 deliveries/s");
  await panel.getByRole("button",{name:"1B credits"}).click();
  await expect(panel).toContainText("385.80 deliveries/s");
  await expect(panel).toContainText("3,859 deliveries/s");
  await expect(panel).not.toContainText("$");
  await expect(panel.getByRole("link")).toHaveAttribute("href","/dashboard?mode=production&section=billing");
  expect(await standard.innerText()).toBe(before);
});
