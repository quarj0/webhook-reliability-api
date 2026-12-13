import { expect, test } from "@playwright/test";

const feed = {
  rates: { USD: 0.08, EUR: 0.07, updatedAt: "2026-11-11T00:00:00Z" },
};

test("pricing defaults to exact USD list prices without loading rates", async ({
  page,
}) => {
  let lookups = 0;
  await page.route("**/api/display-currency", (route) => {
    lookups += 1;
    return route.fulfill({ json: feed });
  });
  await page.goto("/#pricing");
  await expect(
    page.locator("#pricing").getByText("USD 16.99", { exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("radio", { name: /^USD/ })).toBeChecked();
  await expect(page.locator("#pricing").getByText("All payments are charged in GHS.", { exact: true })).toHaveCount(1);
  await expect(page.locator("#pricing").getByText(/Estimated · charged/)).toHaveCount(0);
  expect(lookups, "USD list prices need no rate lookup").toBe(0);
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
  await expect(free.getByRole("definition").first()).toHaveText("1");
  await expect(free).toContainText("7 days of terminal delivery history");
  await expect(team).toContainText("250,000 event units / 30-day period");
  await expect(team).toContainText("90 days of terminal delivery history");
  await expect(team).toContainText("Unused units expire at period end");
  await expect(team).toContainText("Optional automatic renewal (eligible cards)");
  await expect(flex).toContainText("25,000 prepaid event credits");
  await expect(flex).toContainText("30 days of terminal delivery history");
  await expect(flex).toContainText("Unused active credits carry forward");
  await expect(free.getByRole("list", { name: "Included features" })).toContainText("Signed webhook delivery");
  await expect(free).toContainText("manually replay retained failures");
  await expect(free).toContainText("routing where available");
  await expect(free).toContainText("verified workspace owners");
  await expect(free).toContainText("JSON field mapping on supported destinations");
  await expect(flex).toContainText("Everything in Free, plus");
  await expect(flex).toContainText("Invite teammates and assign workspace roles");
  await expect(team).toContainText("Includes Flex features, with a prepaid Team allowance");
  await expect(pricing.getByText(/Start free, buy credits as you go/)).toBeVisible();
  await expect(pricing.locator("article").getByRole("heading", { level: 3 })).toHaveText(["Free", "Flex", "Team"]);
  await expect(pricing.getByText(/Up to (3|10) active projects/)).toHaveCount(0);
  await expect(flex).not.toContainText("calendar month");
  await expect(team).not.toContainText("prepaid event credits");
  await expect(flex).toContainText("Advanced routing conditions");
  await expect(team).toContainText("Custom webhook delivery alerts");
  await expect(pricing.getByText("Compare plan features", { exact: true })).toHaveCount(0);
  const option = (code: string) =>
    page.locator(".currency-option", { hasText: code });
  await option("EUR").click();
  await expect(team.getByText("≈ EUR 14.87", { exact: true })).toBeVisible();
  await expect(flex.getByText("≈ EUR 2.62", { exact: true })).toBeVisible();
  await page.getByText("About currency conversion", { exact: true }).click();
  await expect(
    page.getByText(/Reference rates dated 2026-11-11/),
  ).toBeVisible();
  await expect(page.getByText(/Your bank converts the charge/)).toBeVisible();
  await option("USD").click();
  await expect(team.getByText("USD 16.99", { exact: true })).toBeVisible();
  await expect(flex.getByText("USD 2.99", { exact: true })).toBeVisible();
  await expect(page.getByText("Choose GHS or EUR to see estimated equivalents.")).toBeVisible();
  await expect(page.getByText(/Reference rates dated/)).toHaveCount(0);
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
    page.locator("#pricing").getByText("≈ GHS 212.38", { exact: true }),
  ).toBeVisible();
  await expect(flex.getByText("≈ GHS 37.38", { exact: true })).toBeVisible();
  await expect(page.locator("#pricing").getByText(/≈/)).toHaveCount(2);
});

test("a retired automatic preference falls back to USD", async ({ page }) => {
  await page.addInitScript(() =>
    localStorage.setItem("hookstride:display-currency:v1", "auto"),
  );
  await page.route("**/api/display-currency", (route) => route.fulfill({ json: feed }));
  await page.goto("/#pricing");
  await expect(page.getByRole("radio", { name: /^USD/ })).toBeChecked();
  await expect(page.getByText("USD 16.99", { exact: true })).toBeVisible();
});

test("failed GHS conversion keeps exact USD list prices usable", async ({ page }) => {
  await page.route("**/api/display-currency", (route) =>
    route.fulfill({ status: 503, json: {} }),
  );
  await page.goto("/#pricing");
  await page.locator(".currency-option", { hasText: "GHS" }).click();
  await expect(
    page.locator("#pricing").getByText("USD 16.99", { exact: true }),
  ).toBeVisible();
  await page.getByText("About currency conversion", { exact: true }).click();
  await expect(
    page.locator(".currency-info").getByText("Conversion is unavailable. USD list prices are shown.", { exact: true }),
  ).toBeVisible();
});

test("saved GHS preference shows estimated prices with a rates request", async ({ page }) => {
  let lookups = 0;
  await page.addInitScript(() => localStorage.setItem("hookstride:display-currency:v1", "GHS"));
  await page.route("**/api/display-currency", (route) => {
    lookups += 1;
    return route.fulfill({ json: feed });
  });
  await page.goto("/#pricing");
  await expect(page.getByRole("radio", { name: /^GHS/ })).toBeChecked();
  await expect(page.locator("#pricing").getByText("≈ GHS 212.38", { exact: true })).toBeVisible();
  expect(lookups).toBe(1);
  await page.locator(".currency-option", { hasText: "USD" }).click();
  await expect(page.getByText("USD 16.99", { exact: true })).toBeVisible();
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
        currency === "USD" ? "USD 16.99" : new RegExp("≈ " + currency),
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
