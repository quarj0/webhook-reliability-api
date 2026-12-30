import { expect, test } from "@playwright/test";

for (const width of [1366, 390]) {
  test("homepage separates build versus buy from platform comparisons at " + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 768 });
    await page.route("https://status.hookstride.com/**", route => route.abort());
    await page.goto("/", { waitUntil: "domcontentloaded" });
    const build = page.locator("#build-vs-buy");
    const buildLink = build.getByRole("link", { name: "Compare building your own webhook system →" });
    const platforms = build.getByRole("region", { name: "Compare Hookstride with other webhook platforms." });
    await expect(buildLink).toHaveAttribute("href", "/compare/build-vs-buy");
    await expect(platforms.getByRole("heading", { level: 2 })).toBeVisible();
    await expect(platforms.getByRole("heading", { name: "Hookstride vs Svix", exact: true })).toBeVisible();
    await expect(platforms.getByRole("heading", { name: "Hookstride vs Hookdeck", exact: true })).toBeVisible();
    await expect(platforms.getByRole("link", { name: "Read the comparison →", exact: true })).toHaveCount(2);
    const linkBox = await buildLink.boundingBox();
    const headingBox = await platforms.getByRole("heading", { level: 2 }).boundingBox();
    expect(headingBox!.y).toBeGreaterThan(linkBox!.y + linkBox!.height + 24);
    const cards = await platforms.locator(".intro-cards > article").evaluateAll(items => items.map(item => {
      const { left, top, right } = item.getBoundingClientRect();
      return { left, top, right };
    }));
    if (width === 1366) {
      expect(Math.abs(cards[0].top - cards[1].top)).toBeLessThan(2);
      expect(cards[1].left).toBeGreaterThan(cards[0].right);
    } else {
      expect(cards[1].top).toBeGreaterThan(cards[0].top);
    }
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  });
}
