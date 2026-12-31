import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";

const cases = [
  ["saas-webhooks", "Send webhooks from your SaaS"],
  ["incoming-webhooks", "Receive and route Stripe, Paystack and GitHub webhooks"],
  ["booking-order-payment-events", "Reliable booking, order and payment events"],
] as const;

for (const theme of ["light", "dark"] as const) {
  for (const width of [320, 1366]) {
    test(`use cases use the public design at ${width}px in ${theme} mode`, async ({ page }) => {
      await page.setViewportSize({ width, height: 800 });
      await page.emulateMedia({ colorScheme: theme });
      await page.goto("/use-cases");
      await expect(page.getByRole("heading", { level: 1, name: "Webhook patterns for real applications." })).toBeVisible();
      await expect(page.getByRole("region", { name: "Explore use cases" })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
      for (const [slug, title] of cases) {
        const link = page.locator(`a[href="/use-cases/${slug}"]`);
        await expect(link).toBeVisible();
        await link.click();
        await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
        await expect(page.getByRole("region", { name: "Architecture overview" })).toBeVisible();
        await expect(page.getByText("Frequently asked questions")).toBeVisible();
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
        await page.getByRole("link", { name: "All use cases" }).click();
        await expect(page.getByRole("heading", { level: 1 })).toHaveText("Webhook patterns for real applications.");
      }
    });
  }
}

test("public source positioning describes the catalog rather than a fixed provider shortlist", async ({ page }) => {
  const catalog = JSON.parse(readFileSync(
    new URL("../../src/data/public-provider-catalog.json", import.meta.url), "utf8",
  )) as unknown[];
  const label = catalog.length >= 100 ? "Explore 100+ webhook sources" : "Explore webhook sources";
  await page.goto("/");
  const catalogLink = page.getByRole("link", { name: label, exact: true });
  await expect(catalogLink).toBeVisible();
  await expect(catalogLink).toHaveAttribute("href", "/integrations");
  await page.goto("/use-cases/incoming-webhooks");
  await expect(page.getByRole("heading", {
    level: 1, name: "Receive and route incoming webhooks",
  })).toBeVisible();
});
