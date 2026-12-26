import { expect, test } from "@playwright/test";

test("public footer preserves reference, community, support and all policy destinations", async ({ page, isMobile }) => {
  await page.goto("/");
  const footer = page.getByRole("navigation", { name: "Footer navigation" });
  for (const href of ["/docs/reference", "/tools", "/support", "/security", "/terms", "/privacy",
    "/billing-policy", "/acceptable-use", "/cookies", "/data-processing", "/subprocessors", "/security-policy", "/changelog",
    "https://discord.gg/G9TPsSbcrf", "https://status.hookstride.com/"]) {
    await expect(footer.locator('a[href="' + href + '"]')).toBeVisible();
  }
  for (const width of isMobile ? [320, 412] : [768, 1024, 1366]) {
    await page.setViewportSize({ width, height: 768 });
    await expect.poll(() => footer.getByRole("link").evaluateAll(links => links.every(link => {
      const rect = link.getBoundingClientRect();
      return rect.left >= 0 && rect.right <= document.documentElement.clientWidth + 1;
    }))).toBe(true);
  }
});
