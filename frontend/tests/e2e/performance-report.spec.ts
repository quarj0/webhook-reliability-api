import { expect, test } from "@playwright/test";

test("public performance report shows measured intake and its limits", async ({ page }) => {
  // Keep this fixture browser test isolated from live services and assets.
  await page.route("**/*", async (route) => {
    if (new URL(route.request().url()).origin === "http://127.0.0.1:3211") {
      await route.continue();
    } else {
      await route.abort();
    }
  });
  const response = await page.goto("/docs/performance");
  expect(response?.status()).toBe(200);
  const main = page.getByRole("main");
  await expect(main.getByRole("heading", { name: "Webhook intake benchmark" })).toBeVisible();
  await expect(main.getByText("4,160", { exact: true })).toBeVisible();
  await expect(main.getByText("520 requests per second", { exact: true })).toBeVisible();
  await expect(main.getByText("It was not a production measurement.", { exact: false })).toBeVisible();
  await expect(main.getByText("It does not include webhook delivery to a destination", { exact: false })).toBeVisible();
  await expect(main.getByText("910bb934c2b41364dbe20e6ad5bdf5b3207ec4a0", { exact: true })).toBeVisible();
  const table = main.getByRole("table", { name: /Accepted requests and latency/ });
  await expect(table.getByRole("row")).toHaveCount(8);
  await expect(table.getByRole("cell", { name: "234.53", exact: true })).toBeVisible();
  await expect(table.getByRole("cell", { name: "107.12", exact: true })).toBeVisible();
  await expect(main.getByRole("link", { name: "Developer documentation" })).toHaveAttribute("href", "/docs");
  await expect(main.locator('a[href*="github.com"], a[href*="workers.dev"]')).toHaveCount(0);
  await expect(page.locator('link[rel="canonical"]')).toHaveAttribute("href", "https://hookstride.com/docs/performance");

  await page.setViewportSize({ width: 320, height: 700 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
  const bounds = await table.boundingBox();
  expect(bounds).not.toBeNull();
  expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(320);
});
