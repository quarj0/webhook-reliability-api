import { expect, test } from "@playwright/test";

test("homepage exposes one stable primary heading and real signup and docs routes", async ({ page }) => {
  for (const reducedMotion of ["reduce", "no-preference"] as const) {
    await page.emulateMedia({ reducedMotion });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/");
    const main = page.getByRole("main");
    await expect(main.getByRole("heading", { level: 1 })).toHaveText(/Webhook infrastructure for both directions/i);
    await expect(main.getByRole("link", { name: /Start building free/ })).toHaveAttribute("href", "/login?signup=1");
    await expect(main.getByRole("link", { name: /Explore docs/ })).toHaveAttribute("href", "/docs");
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(3);
  }
});
