import { expect, test } from "@playwright/test";

const feed = {
  rates: { USD: 0.08, EUR: 0.07, updatedAt: "2026-11-11T00:00:00Z" },
};

const legacyCatalog = {
  schema_version: 1,
  currency: "GHS",
  free: { monthly_event_quota: 1_000 },
  team: { amount_minor: 9_900, monthly_event_quota: 100_000, period_days: 30 },
  flex: { amount_minor: 3_000, credits_per_purchase: 10_000 },
};

const revisedCatalog = {
  ...legacyCatalog,
  free: { monthly_event_quota: 50_000 },
  team: { amount_minor: 19_900, monthly_event_quota: 250_000, period_days: 30 },
  flex: { amount_minor: 3_000, credits_per_purchase: 25_000 },
};

test.beforeEach(async ({ page }) => {
  await page.route("**/api/public-billing-catalog", (route) => route.fulfill({ json: revisedCatalog }));
});

test("pricing defaults to USD estimates and loads rates without location lookup", async ({
  page,
}) => {
  let lookups = 0;
  await page.route("**/api/display-currency", (route) => {
    lookups += 1;
    return route.fulfill({ json: feed });
  });
  await page.goto("/#pricing");
  await expect(
    page.locator("#pricing").getByText("≈ USD 15.92", { exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("radio", { name: /^USD/ })).toBeChecked();
  await expect(page.locator("#pricing").getByText("All payments are charged in GHS.", { exact: true })).toHaveCount(1);
  await expect(page.locator("#pricing").getByText(/Estimated · charged/)).toHaveCount(0);
  expect(lookups, "USD default loads the shared exchange-rate feed once").toBe(1);
});

test("actual pricing switches straight to the chosen currency and remembers it", async ({
  page,
}) => {
  await page.route("**/api/display-currency", (route) =>
    route.fulfill({ json: feed }),
  );
  await page.goto("/#pricing");
  const pricing = page.locator("#pricing");
  const free = pricing.locator("article").filter({ has: page.getByRole("heading", { name: "Free", exact: true }) });
  const team = pricing.locator("article").filter({ has: page.getByRole("heading", { name: "Team", exact: true }) });
  const flex = pricing.locator("article").filter({ has: page.getByRole("heading", { name: "Flex", exact: true }) });
  await expect(free).toContainText("50,000 event units / calendar month");
  await expect(free.getByRole("list", { name: "Included features" })).toContainText("Signed webhook delivery");
  await expect(free).toContainText("Dead-letter handling (DLQ): inspect and manually replay retained failures");
  await expect(free).toContainText("Email alerts for permanent failures");
  await expect(free).toContainText("7 days of terminal delivery history");
  await expect(team).toContainText("250,000 event units / 30-day period");
  await expect(team).toContainText("90 days of terminal delivery history");
  await expect(team).toContainText("Unused units expire at period end");
  await expect(team).toContainText("Optional automatic renewal (eligible cards)");
  await expect(team).toContainText("Includes Flex features, with a prepaid Team allowance");
  await expect(team).toContainText("Custom webhook delivery alerts");
  await expect(flex).toContainText("25,000 prepaid event credits");
  await expect(flex).toContainText("30 days of terminal delivery history");
  await expect(flex).toContainText("Unused active credits carry forward");
  await expect(flex).toContainText("Everything in Free, plus");
  await expect(flex).toContainText("Invite teammates and assign workspace roles");
  await expect(flex).toContainText("Advanced routing conditions on supported incoming connections");
  await expect(flex).toContainText("Payload transformation preview");
  await expect(flex).toContainText("Slack delivery alerts");
  await expect(free).not.toContainText("Slack delivery alerts");
  await expect(flex).not.toContainText("Custom webhook delivery alerts");
  await expect(flex).not.toContainText("calendar month");
  await expect(team).not.toContainText("prepaid event credits");
  for (const [card, projects, routes, refs] of [[free, "1", "5", "100"], [flex, "3", "25", "1,000"], [team, "10", "100", "10,000"]] as const) {
    const limits = card.locator('dl[aria-label="Standard resource limits"]');
    await expect(limits.locator("dt")).toHaveCount(7);
    const cap = (name: RegExp) => limits.locator("div").filter({ has: page.locator("dt", { hasText: name }) }).locator("dd");
    await expect(cap(/^active projects?$/)).toHaveText(projects);
    await expect(cap(/^active routes?$/)).toHaveText(routes);
    await expect(cap(/^reference bindings?$/)).toHaveText(refs);
  }
  await expect(pricing.getByText("Compare plan features", { exact: true })).toHaveCount(0);
  await expect(pricing.locator("article h3")).toHaveText(["Free", "Flex", "Team"]);
  await expect(pricing.getByText(/Project limits apply per workspace; other resource limits apply per project/)).toBeVisible();
  for (const card of [free, flex, team]) await expect(card.getByRole("link")).toHaveAttribute("href", "/login");
  const option = (code: string) =>
    page.locator(".currency-option", { hasText: code });
  await option("EUR").click();
  await expect(page.getByText("≈ EUR 13.93", { exact: true })).toBeVisible();
  await option("USD").click();
  await expect(page.getByText("≈ USD 15.92", { exact: true })).toBeVisible();
  await page.getByText("About currency conversion", { exact: true }).click();
  await expect(
    page.getByText(/Reference rates dated 2026-11-11/),
  ).toBeVisible();
  await expect(page.getByText(/Your bank converts the charge/)).toBeVisible();
  for (const width of [320, 360, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth - innerWidth,
      ),
      "Pricing overflow at " + width,
    ).toBeLessThanOrEqual(3);
  }
  await page.reload();
  await expect(page.getByRole("radio", { name: /^USD/ })).toBeChecked();
  await option("GHS").click();
  await expect(
    page.locator("#pricing").getByText("GHS 199.00", { exact: true }),
  ).toBeVisible();
  await expect(page.locator("#pricing").getByText(/≈/)).toHaveCount(0);
});

test("a retired automatic preference falls back to USD", async ({ page }) => {
  await page.addInitScript(() =>
    localStorage.setItem("hookstride:display-currency:v1", "auto"),
  );
  await page.route("**/api/display-currency", (route) => route.fulfill({ json: feed }));
  await page.goto("/#pricing");
  await expect(page.getByRole("radio", { name: /^USD/ })).toBeChecked();
  await expect(page.getByText("≈ USD 15.92", { exact: true })).toBeVisible();
});

test("failed default USD conversion keeps exact GHS prices usable", async ({ page }) => {
  await page.route("**/api/display-currency", (route) =>
    route.fulfill({ status: 503, json: {} }),
  );
  await page.goto("/#pricing");
  await expect(page.getByRole("radio", { name: /^USD/ })).toBeChecked();
  await expect(
    page.locator("#pricing").getByText("GHS 199.00", { exact: true }),
  ).toBeVisible();
  await page.getByText("About currency conversion", { exact: true }).click();
  await expect(
    page.locator(".currency-info").getByText("Conversion is unavailable. Exact GHS prices are shown.", { exact: true }),
  ).toBeVisible();
});

test("saved GHS preference shows exact prices without a rates request", async ({ page }) => {
  let lookups = 0;
  await page.addInitScript(() => localStorage.setItem("hookstride:display-currency:v1", "GHS"));
  await page.route("**/api/display-currency", (route) => {
    lookups += 1;
    return route.fulfill({ json: feed });
  });
  await page.goto("/#pricing");
  await expect(page.getByRole("radio", { name: /^GHS/ })).toBeChecked();
  await expect(page.locator("#pricing").getByText("GHS 199.00", { exact: true })).toBeVisible();
  expect(lookups).toBe(0);
  await page.locator(".currency-option", { hasText: "USD" }).click();
  await expect(page.getByText("≈ USD 15.92", { exact: true })).toBeVisible();
  expect(lookups).toBe(1);
});

test("existing plan links land on the cards without phone overflow", async ({ page }) => {
  await page.goto("/#plan-comparison");
  const plans = page.getByRole("region", { name: "Plan benefits and limits" });
  await expect(plans).toHaveAttribute("id", "plan-comparison");
  await expect(plans.locator("article h3")).toHaveText(["Free", "Flex", "Team"]);
  await expect(page.locator("details#plan-comparison")).toHaveCount(0);
  for (const width of [320, 390, 768, 1366]) {
    await page.setViewportSize({ width, height: 768 });
    expect(await plans.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(3);
  }
});


for (const width of [320, 390, 768, 1024, 1366]) {
  test(`pricing anchor clears the header and price units stay adjacent in each currency at ${width}px`, async ({ page }) => {
    await page.route("**/api/display-currency", (route) => route.fulfill({ json: feed }));
    await page.setViewportSize({ width, height: 768 });
    await page.goto("/");
    await page.getByRole("navigation", { name: "Main navigation" }).getByRole("link", { name: "Pricing", exact: true }).click();
    await expect(page).toHaveURL(/#pricing$/);
    const pricing = page.locator("#pricing");
    const heading = pricing.getByRole("heading", { name: "Choose the plan that fits your workspace." });
    await expect(heading).toBeInViewport();
    await expect.poll(() => page.evaluate(() => {
      const header = document.querySelector(".site-header");
      const target = document.querySelector("#pricing .section-intro h2");
      if (!header || !target) return false;
      const rect = target.getBoundingClientRect();
      return rect.top >= Math.max(0, header.getBoundingClientRect().bottom) - 1
        && rect.bottom <= innerHeight;
    })).toBe(true);
    // A converted catalog price proves that both client effects (catalog and
    // exchange rates) have settled before interacting with the SSR controls.
    const teamPrice = pricing.locator(".featured-price .pricing-price");
    await expect(teamPrice).toContainText(/≈ USD/);
    for (const currency of ["EUR", "GHS", "USD"]) {
      await pricing.locator(".currency-option", { hasText: currency }).click();
      await expect(teamPrice).toContainText(
        currency === "GHS" ? "GHS 199.00" : new RegExp("≈ " + currency),
      );
      const pairs = await pricing.locator(".pricing-price").evaluateAll((prices) => prices.flatMap((price) => {
        const amount = price.querySelector(".display-price")?.getBoundingClientRect();
        const unit = price.querySelector("small")?.getBoundingClientRect();
        if (!amount || !unit) return [];
        return [{
          gap: unit.left - amount.right,
          centerDelta: Math.abs((unit.top + unit.bottom - amount.top - amount.bottom) / 2),
          fits: unit.right <= price.getBoundingClientRect().right + 2,
        }];
      }));
      expect(pairs).toHaveLength(2);
      for (const pair of pairs) {
        expect(pair.gap, width + "px " + currency).toBeGreaterThanOrEqual(0);
        expect(pair.gap, width + "px " + currency).toBeLessThanOrEqual(8);
        expect(pair.centerDelta, "price-unit alignment at " + width + "px " + currency).toBeLessThanOrEqual(2);
        expect(pair.fits, width + "px " + currency).toBe(true);
      }
    }
  });
}

test("public prices and allowances change together only when the backend supplies a valid catalog", async ({ page }) => {
  let current = legacyCatalog;
  await page.route("**/api/public-billing-catalog", (route) => route.fulfill({ json: current }));
  await page.addInitScript(() => localStorage.setItem("hookstride:display-currency:v1", "GHS"));
  await page.goto("/#pricing");
  const pricing = page.locator("#pricing");
  await expect(pricing.getByText("GHS 99.00", { exact: true })).toBeVisible();
  await expect(pricing.getByText("100,000 event units / 30-day period", { exact: true })).toBeVisible();
  current = revisedCatalog;
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(pricing.getByText("GHS 199.00", { exact: true })).toBeVisible();
  await expect(pricing.getByText("50,000 event units / calendar month", { exact: true })).toBeVisible();
  await expect(pricing.getByText("250,000 event units / 30-day period", { exact: true })).toBeVisible();
  await expect(pricing.getByText("25,000 prepaid event credits", { exact: true })).toBeVisible();
  await expect(pricing.getByText("GHS 30.00", { exact: true })).toBeVisible();
  await expect(pricing.getByText("GHS 99.00", { exact: true })).toHaveCount(0);
  await expect(pricing.getByText("10,000 prepaid event credits", { exact: true })).toHaveCount(0);
});

test("a missing or invalid active catalog cannot leave a stale public price visible", async ({ page }) => {
  const note = "See Billing for verified prices and allowances.";
  await page.addInitScript(() => localStorage.setItem("hookstride:display-currency:v1", "GHS"));
  await page.goto("/#pricing");
  const pricing = page.locator("#pricing");
  await expect(pricing.getByText("GHS 199.00", { exact: true })).toBeVisible();
  await page.route("**/api/public-billing-catalog", (route) => route.fulfill({
    status: 503,
    json: { detail: "Public pricing is unavailable." },
  }));
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(pricing.getByText(note, { exact: false })).toBeVisible();
  await expect(pricing.getByText(/GHS (?:99|199|30)\.00/)).toHaveCount(0);
  await expect(pricing.getByText(/\d,\d{3} (?:event units|prepaid event credits)/)).toHaveCount(0);
  await page.route("**/api/public-billing-catalog", (route) => route.fulfill({
    json: { ...legacyCatalog, currency: "USD" },
  }));
  await page.reload();
  await expect(pricing.getByText(note, { exact: false })).toBeVisible();
  await expect(pricing.getByText(/GHS (?:99|199|30)\.00/)).toHaveCount(0);
  await expect(pricing.getByRole("region", { name: "Plan benefits and limits" }).getByText(/manually replay retained failures/)).toBeVisible();
});

test("pricing limit dividers align on desktop and cards stack on mobile", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("hookstride:display-currency:v1", "GHS"));
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto("/#pricing");
  const plans = page.getByRole("region", { name: "Plan benefits and limits" });
  const cards = plans.locator("article");
  const limits = plans.locator(".pricing-plan-limits");
  await expect(cards).toHaveCount(3);
  await expect(limits).toHaveCount(3);
  await expect(plans.getByText("25,000 prepaid event credits", { exact: true })).toBeVisible();
  await page.evaluate(() => document.fonts.ready.then(() => undefined));

  for (const width of [1024, 1366]) {
    await page.setViewportSize({ width, height: 768 });
    const boxes = await limits.evaluateAll((items) => items.map((item) => {
      const rect = item.getBoundingClientRect();
      return { top: rect.top, left: rect.left };
    }));
    expect(boxes[0].left).toBeLessThan(boxes[1].left);
    expect(boxes[1].left).toBeLessThan(boxes[2].left);
    for (const box of boxes.slice(1)) expect(Math.abs(box.top - boxes[0].top)).toBeLessThanOrEqual(1);
  }

  await page.setViewportSize({ width: 390, height: 768 });
  const stacked = await cards.evaluateAll((items) => items.map((item) => {
    const rect = item.getBoundingClientRect();
    return { top: rect.top, bottom: rect.bottom, left: rect.left };
  }));
  for (let index = 1; index < stacked.length; index += 1) {
    expect(stacked[index].left).toBe(stacked[0].left);
    expect(stacked[index].top).toBeGreaterThan(stacked[index - 1].bottom);
  }
});

test("dev sandbox pricing starts in USD and displays GHS and EUR from those prices", async ({ page }) => {
  await page.route("**/api/public-billing-catalog", (route) => route.fulfill({
    json: { ...revisedCatalog, display_basis: "dev-usd-sandbox" },
  }));
  await page.route("**/api/display-currency", (route) => route.fulfill({ json: feed }));
  await page.goto("/#pricing");
  const pricing = page.locator("#pricing");
  await expect(pricing.getByText("USD 2.99", { exact: true })).toBeVisible();
  await expect(pricing.getByText("USD 16.99", { exact: true })).toBeVisible();
  await expect(pricing.getByText("≈ USD 15.92", { exact: true })).toHaveCount(0);
  await expect(pricing.getByText(/Sandbox list prices/)).toBeVisible();
  await pricing.locator(".currency-option", { hasText: "GHS" }).click();
  await expect(pricing.getByText("≈ GHS 37.38", { exact: true })).toBeVisible();
  await expect(pricing.getByText("≈ GHS 212.38", { exact: true })).toBeVisible();
  await pricing.locator(".currency-option", { hasText: "EUR" }).click();
  await expect(pricing.getByText("≈ EUR 14.87", { exact: true })).toBeVisible();
});
