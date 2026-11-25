import { expect, test } from "@playwright/test";

test("actual pricing offers dated estimates and remembers a manual currency", async ({ page }) => {
  await page.route("**/api/display-currency", route => route.fulfill({ json: {
    currency: "EUR", rates: { USD: 0.08, EUR: 0.07, updatedAt: "2026-11-11T00:00:00Z" },
  } }));
  await page.goto("/#pricing");
  await expect(page.getByRole("heading", { name: "Same core features on Free, Team and Flex." })).toBeVisible();
  const selector = page.getByRole("combobox", { name: "Display currency" });
  await expect(page.getByText("≈ EUR 6.93", { exact: true })).toBeVisible();
  await selector.selectOption("USD");
  await expect(page.getByText("≈ USD 7.92", { exact: true })).toBeVisible();
  await page.getByText("About currency conversion", { exact: true }).click();
  await expect(page.getByText(/Reference rates dated 2026-11-11/)).toBeVisible();
  await expect(page.getByText(/Your bank converts the charge/)).toBeVisible();
  for (const width of [320, 360, 390, 430, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), "Pricing overflow at " + width).toBeLessThanOrEqual(3);
  }
  await page.reload();
  await expect(selector).toHaveValue("USD");
  await selector.selectOption("GHS");
  await expect(page.locator("#pricing").getByText("GHS 99.00", { exact: true })).toBeVisible();
  await expect(page.locator("#pricing").getByText(/≈/)).toHaveCount(0);
});

test("failed conversion keeps exact GHS prices usable", async ({ page }) => {
  await page.route("**/api/display-currency", route => route.fulfill({ status: 503, json: {} }));
  await page.goto("/#pricing");
  await page.getByRole("combobox", { name: "Display currency" }).selectOption("EUR");
  await expect(page.locator("#pricing").getByText("GHS 99.00", { exact: true })).toBeVisible();
  await page.getByText("About currency conversion", { exact: true }).click();
  await expect(page.getByText("Conversion is unavailable. Exact GHS prices are shown.")).toBeVisible();
});
