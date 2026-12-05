import { expect, test } from "@playwright/test";

const feed = {
  rates: { USD: 0.08, EUR: 0.07, updatedAt: "2026-11-11T00:00:00Z" },
};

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
  await expect(page.locator("#pricing").getByText("USD and EUR amounts are estimates. All payments are charged in GHS.", { exact: true })).toHaveCount(1);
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
  await expect(free.getByRole("list", { name: "Included features" })).toContainText("50,000 event units / calendar month");
  await expect(free).toContainText("No team invitations");
  await expect(free).toContainText("7 days of terminal delivery history");
  await expect(team).toContainText("250,000 event units / 30-day period");
  await expect(team).toContainText("90 days of terminal delivery history");
  await expect(team).toContainText("Unused units expire at period end");
  await expect(team).toContainText("Optional automatic renewal (eligible cards)");
  await expect(flex).toContainText("25,000 prepaid event credits");
  await expect(flex).toContainText("30 days of terminal delivery history");
  await expect(flex).toContainText("Unused active credits carry forward");
  for (const card of [free, team, flex]) {
    await expect(card.getByRole("list", { name: "Included features" }).getByRole("listitem")).toHaveCount(7);
  }
  const option = (code: string) =>
    page.locator(".currency-option", { hasText: code });
  await option("EUR").click();
  await expect(page.getByText("≈ EUR 13.93", { exact: true })).toBeVisible();
  await option("USD").click();
  await expect(page.getByText("≈ USD 15.92", { exact: true })).toBeVisible();
  await pricing.getByText("Compare plan limits and features", { exact: true }).click();
  await expect(pricing.getByText(/not a guarantee of availability today/)).toBeVisible();
  const comparison = pricing.getByRole("table", { name: "Standard plan limits and feature inclusions" });
  await expect(comparison.getByRole("row", { name: /Active projects/ }).getByRole("cell")).toHaveText(["1", "3", "10"]);
  await expect(comparison.getByRole("row", { name: /Advanced routing/ }).getByRole("cell")).toHaveText(["Not included", "Included", "Included"]);
  await expect(comparison.getByRole("row", { name: /advanced recovery/ }).getByRole("cell")).toHaveText(["Not included", "Not included", "Included"]);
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

test("billing policy uses the saved display currency or USD by default without changing settlement", async ({ page }) => {
  await page.route("**/api/display-currency", (route) => route.fulfill({ json: feed }));
  await page.goto("/billing-policy");
  const offers = page.getByRole("list", { name: "Standard revised offers" });
  await expect(page.getByRole("radio", { name: /^USD/ })).toBeChecked();
  await expect(offers.getByText("≈ USD 15.92", { exact: true })).toBeVisible();
  await expect(offers.getByText("≈ USD 2.40", { exact: true })).toBeVisible();
  await expect(page.getByText("USD and EUR amounts are estimates. All payments are charged in GHS.", { exact: true })).toHaveCount(1);
  await expect(page.getByText(/Estimated · charged/)).toHaveCount(0);
  await page.locator(".currency-option", { hasText: "EUR" }).click();
  await expect(offers.getByText("≈ EUR 13.93", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("radio", { name: /^EUR/ })).toBeChecked();
  await page.locator(".currency-option", { hasText: "GHS" }).click();
  await expect(offers.getByText("GHS 199.00", { exact: true })).toBeVisible();
  await expect(offers.getByText("GHS 30.00", { exact: true })).toBeVisible();
  await expect(offers.getByRole("listitem").filter({ hasText: /^Free:/ })).toContainText("50,000 event units per calendar month");
  await expect(offers.getByRole("listitem").filter({ hasText: /^Team:/ })).toContainText("250,000 event units per paid 30-day period");
  await expect(offers.getByRole("listitem").filter({ hasText: /^Flex:/ })).toContainText("25,000 prepaid credits");
});

test("the plan comparison deep link opens the actual benefits table", async ({ page }) => {
  await page.goto("/#plan-comparison");
  const comparison = page.locator("details#plan-comparison");
  await expect(comparison).toHaveAttribute("open", "");
  await expect(comparison.getByRole("table", { name: "Standard plan limits and feature inclusions" })).toBeVisible();
});
