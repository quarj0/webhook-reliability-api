import { test, expect } from "@playwright/test";

test("production marketing still uses the released v1 and legacy billing contract", async ({ page }) => {
  await page.route("**/api/public-billing-catalog", route => route.fulfill({status:503,body:"{}"}));
  await page.goto("/");
  await expect(page.locator("main")).toContainText("/api/v1/events/");
  await expect(page.locator("main")).not.toContainText("/api/v2/events/");
  await expect(page.locator("main")).not.toContainText("From $100");
  await page.goto("/pricing");
  await expect(page.getByText("Public catalog unavailable:", {exact:false})).toBeVisible();
  await expect(page.locator("main")).not.toContainText("1 credit per");
  await expect(page.locator("main")).not.toContainText("From $100");
  await page.goto("/docs");
  await expect(page.locator("main")).toContainText("/api/v1/events/");
});
for(const colorScheme of ["light", "dark"] as const) for(const width of [320,1366]) {
  test(`changelog navigation and responsive shell (${colorScheme}, ${width})`, async ({ page }) => {
    await page.emulateMedia({ colorScheme });
    await page.setViewportSize({ width, height: 850 });
    await page.goto("/");
    await page.getByRole("link", {name:"Changelog", exact:true}).click();
    await expect(page).toHaveURL(/\/changelog$/);
    await expect(page.getByRole("heading", {name:"What’s new at Hookstride."})).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 1);
    await expect(page.locator("link[rel=canonical]")).toHaveAttribute("href", "https://hookstride.com/changelog");
  });
}
