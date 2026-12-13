import { expect, test } from "@playwright/test";

const feed = {
  rates: { USD: 0.08, EUR: 0.07, updatedAt: "2026-11-11T00:00:00Z" },
};

test.beforeEach(async ({page}) => {
  await page.route("**/api/public-usd-offers", route => route.fulfill({ status: 404, json: null }));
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
  await expect(free).toContainText("1,000 event units / calendar month");
  await expect(free).toContainText("One active project");
  await expect(free).toContainText("7 days of completed and failed delivery history");
  await expect(team).toContainText("100,000 event units / 30-day period");
  await expect(team).toContainText("90 days of completed and failed delivery history");
  await expect(team).toContainText("Unused units expire at period end");
  await expect(team).toContainText("Optional automatic renewal (eligible cards)");
  await expect(flex).toContainText("10,000 prepaid event credits");
  await expect(flex).toContainText("30 days of completed and failed delivery history");
  await expect(flex).toContainText("Unused active credits carry forward");
  await expect(free.getByRole("list", { name: "Included features" })).toContainText("signed outbound webhooks");
  await expect(free).toContainText("manually replay retained failures one at a time");
  await expect(free).toContainText("not a separate queue");
  await expect(free).toContainText("routing where incoming connections are enabled");
  await expect(free).toContainText("for verified workspace owners when email delivery is configured");
  await expect(free).toContainText("payload transformations where supported by the destination");
  await expect(flex).toContainText("Everything in Free, plus");
  await expect(flex).toContainText("Team collaboration with role-based workspace permissions");
  await expect(team).toContainText("Includes Flex features, with a prepaid Team allowance");
  await expect(pricing.getByText(/Build, test and launch with Free, purchase credits as you need them with Flex/)).toBeVisible();
  await expect(pricing.locator("article").getByRole("heading", { level: 3 })).toHaveText(["Free", "Flex", "Team"]);
  await expect(pricing.getByText(/Up to (3|10) active projects/)).toHaveCount(0);
  await expect(flex).not.toContainText("calendar month");
  await expect(team).not.toContainText("prepaid event credits");
  await expect(pricing.getByText(/typed advanced routing|Slack alerts|custom webhook alerts|30-day analytics/i)).toHaveCount(0);
  await expect(pricing.getByText("Compare plan features", { exact: true })).toHaveCount(0);
  const option = (code: string) =>
    page.locator(".currency-option", { hasText: code });
  await option("EUR").click();
  await expect(team.getByText("≈ EUR 6.93", { exact: true })).toBeVisible();
  await expect(flex.getByText("≈ EUR 2.10", { exact: true })).toBeVisible();
  await option("USD").click();
  await expect(team.getByText("≈ USD 7.92", { exact: true })).toBeVisible();
  await expect(flex.getByText("≈ USD 2.40", { exact: true })).toBeVisible();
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

test("the existing plan comparison deep link leads to the pricing cards without phone overflow", async ({ page }) => {
  await page.goto("/#plan-comparison");
  const comparison = page.getByRole("region", { name: "Plan benefits and limits" });
  await expect(comparison).toHaveAttribute("id", "plan-comparison");
  await expect(comparison.getByRole("heading")).toHaveText(["Free", "Flex", "Team"]);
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
    const heading = pricing.getByRole("heading", { name: "Simple, flexible pricing." });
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

test("public pricing switches to exact USD only for an active backend catalog", async ({ page }) => {
  await page.route("**/api/public-usd-offers", route => route.fulfill({ json: {
    schema_version: 1, list_currency: "USD", settlement_currency: "GHS",
    free: { monthly_event_quota: 50_000 },
    flex: { first_bundle_minor: 299, additional_bundle_minor: 300, credits_per_bundle: 25_000 },
    team: { amount_minor: 1699, period_days: 30, event_quota: 250_000 },
  }}));
  await page.goto("/#pricing");
  const pricing = page.locator("#pricing");
  await expect(pricing.getByText("$2.99", { exact: true })).toBeVisible();
  await expect(pricing.getByText("$16.99", { exact: true })).toBeVisible();
  for (const allowance of ["50,000 event units / calendar month", "25,000 prepaid event credits", "250,000 event units / 30-day period"]) {
    await expect(pricing.getByText(allowance, { exact: true })).toBeVisible();
  }
  await expect(pricing.getByText("All payments are charged in GHS.", { exact: true })).toBeVisible();
  await expect(pricing.getByText(/Review the exact GHS total/)).toBeVisible();
  await expect(pricing.getByText(/Upcoming|Optional automatic renewal|GHS 99\.00|GHS 30\.00/)).toHaveCount(0);
});

test("a public pricing outage does not advertise an unverified amount", async ({ page }) => {
  await page.route("**/api/public-usd-offers", route => route.fulfill({ status: 503, json: null }));
  await page.goto("/#pricing");
  const pricing = page.locator("#pricing");
  await expect(pricing.getByText("See Billing", { exact: true })).toHaveCount(2);
  await expect(pricing.getByText(/workspace’s Billing page for current prices/)).toBeVisible();
  await expect(pricing.getByText(/\$16\.99|\$2\.99|GHS 99\.00|GHS 30\.00/)).toHaveCount(0);
});

test("an incomplete USD catalog does not mix USD prices with legacy allowances", async ({ page }) => {
  await page.route("**/api/public-usd-offers", route => route.fulfill({ json: {
    schema_version: 1, list_currency: "USD", settlement_currency: "GHS",
    flex: { first_bundle_minor: 299, additional_bundle_minor: 300 },
    team: { amount_minor: 1699, period_days: 30 },
  }}));
  await page.goto("/#pricing");
  const pricing = page.locator("#pricing");
  await expect(pricing.getByText("See Billing", { exact: true })).toHaveCount(2);
  await expect(pricing.locator(".pricing-plan-allowance")).toHaveCount(0);
});
