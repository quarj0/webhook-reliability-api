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

test.beforeEach(async ({ page }) => {
  await page.route("**/api/public-billing-catalog", (route) => route.fulfill({ json: legacyCatalog }));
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
    page.locator("#pricing").getByText("≈ USD 7.92", { exact: true }),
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
  await expect(free.getByRole("list", { name: "Included features" })).toContainText("1,000 event units / calendar month");
  await expect(free).toContainText("No team invitations");
  await expect(free).toContainText("7 days of terminal delivery history");
  await expect(team).toContainText("100,000 event units / 30-day period");
  await expect(team).toContainText("90 days of terminal delivery history");
  await expect(team).toContainText("Unused units expire at period end");
  await expect(team).toContainText("Optional automatic renewal (eligible cards)");
  await expect(flex).toContainText("10,000 prepaid event credits");
  await expect(flex).toContainText("30 days of terminal delivery history");
  await expect(flex).toContainText("Unused active credits carry forward");
  await expect(pricing.getByRole("list", { name: "Shared plan benefits" })).toContainText("Signed outbound webhooks");
  await expect(pricing.getByRole("list", { name: "Shared plan benefits" })).toContainText("Delivery attempts and manual replay");
  await expect(free).toContainText("One active project");
  await expect(flex).toContainText("Additional projects");
  await expect(team).toContainText("Additional projects");
  await expect(pricing.getByText(/Up to (3|10) active projects/)).toHaveCount(0);
  await expect(flex).not.toContainText("calendar month");
  await expect(team).not.toContainText("prepaid event credits");
  const option = (code: string) =>
    page.locator(".currency-option", { hasText: code });
  await option("EUR").click();
  await expect(team.getByText("≈ EUR 6.93", { exact: true })).toBeVisible();
  await expect(flex.getByText("≈ EUR 2.10", { exact: true })).toBeVisible();
  await option("USD").click();
  await expect(team.getByText("≈ USD 7.92", { exact: true })).toBeVisible();
  await expect(flex.getByText("≈ USD 2.40", { exact: true })).toBeVisible();
  await pricing.getByText("Compare plan features", { exact: true }).click();
  const comparison = pricing.locator("details#plan-comparison");
  await expect(comparison.getByRole("region", { name: "Monitoring and recovery" })).toBeVisible();
  const benefit = (name: string) => comparison.locator(".pricing-feature-row").filter({
    has: page.getByText(name, { exact: true }),
  });
  await expect(benefit("Dead-letter handling (DLQ)")).toContainText("manually replay retained failures one at a time");
  await expect(benefit("Dead-letter handling (DLQ)")).toContainText("not a separate queue");
  await expect(benefit("Incoming routing")).toContainText("Where incoming connections are enabled");
  await expect(benefit("Delivery alerts")).toContainText("Verified workspace owners");
  await expect(benefit("Payload transformations")).toContainText("Where supported by the destination");
  await expect(benefit("Team invitations")).toContainText("Flex and Team");
  await expect(comparison.getByText(/event units \/|accepted event units|prepaid event credits|GHS 99|GHS 30/)).toHaveCount(0);
  await expect(comparison.getByText(/typed advanced routing|Slack alerts|custom webhook alerts|30-day analytics/i)).toHaveCount(0);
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
    page.locator("#pricing").getByText("GHS 99.00", { exact: true }),
  ).toBeVisible();
  await expect(flex.getByText("GHS 30.00", { exact: true })).toBeVisible();
  await expect(page.locator("#pricing").getByText(/≈/)).toHaveCount(0);
});

test("a retired automatic preference falls back to USD", async ({ page }) => {
  await page.addInitScript(() =>
    localStorage.setItem("hookstride:display-currency:v1", "auto"),
  );
  await page.route("**/api/display-currency", (route) => route.fulfill({ json: feed }));
  await page.goto("/#pricing");
  await expect(page.getByRole("radio", { name: /^USD/ })).toBeChecked();
  await expect(page.getByText("≈ USD 7.92", { exact: true })).toBeVisible();
});

test("failed default USD conversion keeps exact GHS prices usable", async ({ page }) => {
  await page.route("**/api/display-currency", (route) =>
    route.fulfill({ status: 503, json: {} }),
  );
  await page.goto("/#pricing");
  await expect(page.getByRole("radio", { name: /^USD/ })).toBeChecked();
  await expect(
    page.locator("#pricing").getByText("GHS 99.00", { exact: true }),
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
  await expect(page.locator("#pricing").getByText("GHS 99.00", { exact: true })).toBeVisible();
  expect(lookups).toBe(0);
  await page.locator(".currency-option", { hasText: "USD" }).click();
  await expect(page.getByText("≈ USD 7.92", { exact: true })).toBeVisible();
  expect(lookups).toBe(1);
});

test("the plan comparison deep link opens the grouped capability matrix without phone overflow", async ({ page }) => {
  await page.goto("/#plan-comparison");
  const comparison = page.locator("details#plan-comparison");
  await expect(comparison).toHaveAttribute("open", "");
  for (const title of ["Sending and delivery", "Monitoring and recovery", "Incoming connections and payloads", "Workspace access"]) {
    await expect(comparison.getByRole("region", { name: title, exact: true })).toBeVisible();
  }
  for (const width of [320, 390, 768, 1366]) {
    await page.setViewportSize({ width, height: 768 });
    expect(await comparison.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(3);
  }
});


test("pricing anchor clears the header and price units stay adjacent in each currency", async ({ page }) => {
  test.setTimeout(60_000);
  await page.route("**/api/display-currency", (route) => route.fulfill({ json: feed }));
  for (const width of [320, 390, 768, 1024, 1366]) {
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
    for (const currency of ["USD", "EUR", "GHS"]) {
      await pricing.locator(".currency-option", { hasText: currency }).click();
      await expect(pricing.locator(".featured-price .pricing-price")).toContainText(
        currency === "GHS" ? "GHS 99.00" : new RegExp("≈ " + currency),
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
  }
});

test("public prices and allowances change together only when the backend supplies a valid catalog", async ({ page }) => {
  let current = legacyCatalog;
  await page.route("**/api/public-billing-catalog", (route) => route.fulfill({ json: current }));
  await page.addInitScript(() => localStorage.setItem("hookstride:display-currency:v1", "GHS"));
  await page.goto("/#pricing");
  const pricing = page.locator("#pricing");
  await expect(pricing.getByText("GHS 99.00", { exact: true })).toBeVisible();
  await expect(pricing.getByText("100,000 event units / 30-day period", { exact: true })).toBeVisible();
  current = {
    ...legacyCatalog,
    free: { monthly_event_quota: 50_000 },
    team: { amount_minor: 19_900, monthly_event_quota: 250_000, period_days: 30 },
    flex: { amount_minor: 3_000, credits_per_purchase: 25_000 },
  };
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
  await expect(pricing.getByText("GHS 99.00", { exact: true })).toBeVisible();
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
  await expect(pricing.getByRole("region", { name: "Monitoring and recovery" })).toBeHidden();
  await pricing.getByText("Compare plan features", { exact: true }).click();
  await expect(pricing.getByRole("region", { name: "Monitoring and recovery" })).toBeVisible();
});
