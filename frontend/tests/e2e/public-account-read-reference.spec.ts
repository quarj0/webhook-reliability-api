import { expect, test } from "@playwright/test";

test("production reference documents read-only account destination and delivery operations", async ({ page }) => {
  await page.route("**/*", (route) => {
    if (new URL(route.request().url()).origin === "http://127.0.0.1:3211") {
      return route.continue();
    }
    return route.abort();
  });
  await page.goto("/docs/reference");
  for (const title of ["List project destinations", "Read a project destination", "Read project delivery totals"]) {
    await expect(page.locator("details[id^='endpoint-get-control-v1-projects-'] summary").filter({ hasText: title })).toBeVisible();
  }
});
