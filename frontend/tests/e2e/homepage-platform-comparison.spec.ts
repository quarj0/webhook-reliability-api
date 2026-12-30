import { expect, test } from "@playwright/test";

for (const width of [1366, 390]) {
  test("homepage preserves comparison and build-vs-buy routes at " + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 768 });
    await page.goto("/");
    const compare = page.locator("#compare");
    await expect(compare.getByRole("heading", { name: "Compare webhook platforms." })).toBeVisible();
    for (const name of ["Svix", "Hookdeck", "Hook0"]) {
      await expect(compare.getByRole("link", { name, exact: true })).toHaveAttribute("href", "/compare/" + name.toLowerCase());
    }
    await expect(compare.getByRole("link", { name: "Compare build vs. buy" })).toHaveAttribute("href", "/compare/build-vs-buy");
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(3);
  });
}
