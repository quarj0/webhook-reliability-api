import { expect, test } from "@playwright/test";

for (const [slug, title, competitor] of [
  ["hookdeck", "Hookstride vs Hookdeck", "Hookdeck Event Gateway"],
  ["svix", "Hookstride vs Svix", "Svix"],
] as const) {
  test(title + " is focused and readable", async ({ page, isMobile }) => {
    await page.route("https://status.hookstride.com/**", (route) => route.abort());
    const response = await page.goto("/compare/" + slug);
    expect(response?.status()).toBe(200);
    const main = page.locator("main");
    await expect(main.getByRole("heading", { name: title, level: 1 })).toBeVisible();
    const table = main.getByRole("table", { name: "Compare capabilities" });
    await expect(table.getByRole("columnheader", { name: competitor })).toHaveCount(1);
    await expect(table.getByRole("rowheader", { name: "Routing and fan-out" })).toBeVisible();
    await expect(table.getByRole("rowheader", { name: "Payload transformations" })).toBeVisible();
    const replay = table.getByRole("row").filter({ has: page.getByRole("rowheader", { name: "Replay and polling" }) });
    await expect(replay).toContainText(/manual replay/i);
    await expect(replay).toContainText(/automatic recovery/i);
    await expect(replay).toContainText(/polling/i);
    for (const cell of await table.getByRole("cell").all()) {
      await expect(cell).toHaveText(/\S/);
    }
    await expect(main.getByRole("heading", {
      name: /choose the right approach|sources and pricing verification|frequently asked questions/i,
    })).toHaveCount(0);
    await expect(main.getByRole("link", { name: "View Hookstride pricing" })).toHaveAttribute("href", "/#pricing");
    for (const width of isMobile ? [320, 390, 600, 720, 768] : [1024, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      const layout = await table.evaluate((element) => {
        const bounds = element.getBoundingClientRect();
        return {
          fits: bounds.left >= 0 && bounds.right <= window.innerWidth + 1 &&
            document.documentElement.scrollWidth <= window.innerWidth + 1,
          labels: getComputedStyle(element.querySelector(".comparison-mobile-label")!).display,
        };
      });
      expect(layout.fits, "comparison fits at " + width + "px").toBe(true);
      expect(layout.labels).toBe(width <= 720 ? "block" : "none");
    }
  });
}

test("comparison index links to both competitors without overflow", async ({ page }) => {
  await page.route("https://status.hookstride.com/**", (route) => route.abort());
  await page.setViewportSize({ width: 320, height: 900 });
  await page.goto("/compare");
  await expect(page.locator("main").getByRole("link", { name: /Hookstride vs Hookdeck/ })).toHaveAttribute("href", "/compare/hookdeck");
  await expect(page.locator("main").getByRole("link", { name: /Hookstride vs Svix/ })).toHaveAttribute("href", "/compare/svix");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
});
