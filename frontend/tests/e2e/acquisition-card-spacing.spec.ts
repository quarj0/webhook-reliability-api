import { expect, test } from "@playwright/test";

for (const path of ["/use-cases", "/compare"] as const) {
  test(`${path} cards have clear spacing from the hero and each other`, async ({ page }) => {
    await page.route("https://status.hookstride.com/**", (route) => route.abort());
    await page.goto(path, { waitUntil: "domcontentloaded" });

    const isComparison = path === "/compare";
    const hero = page.locator(isComparison ? ".comparison-page .comparison-intro" : ".acq-page .page-hero");
    const cards = page.locator(isComparison ? ".comparison-index > article" : ".acq-body > .intro-cards > article");
    await expect(hero).toBeVisible();
    await expect(cards.first()).toBeVisible();
    await expect(cards.nth(1)).toBeVisible();

    const heroRect = await hero.boundingBox();
    const boxes = await cards.evaluateAll((items) => items.map((item) => {
      const { left, top, right, bottom } = item.getBoundingClientRect();
      return { left, top, right, bottom };
    }));
    expect(boxes[0].top - (heroRect!.y + heroRect!.height)).toBeGreaterThanOrEqual(19);

    for (const [index, a] of boxes.entries()) {
      expect(a.left).toBeGreaterThanOrEqual(0);
      expect(a.right).toBeLessThanOrEqual(page.viewportSize()!.width + 1);
      for (const b of boxes.slice(index + 1)) {
        const horizontalGap = Math.max(b.left - a.right, a.left - b.right);
        const verticalGap = Math.max(b.top - a.bottom, a.top - b.bottom);
        expect(Math.max(horizontalGap, verticalGap)).toBeGreaterThanOrEqual(15);
      }
    }
  });
}
