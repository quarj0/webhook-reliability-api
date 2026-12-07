import { expect, test } from "@playwright/test";

test("public reference documents incoming sources and failure alert reads", async ({ page }) => {
  await page.route("**/*", (route) => {
    if (new URL(route.request().url()).origin === "http://127.0.0.1:3211") {
      return route.continue();
    }
    return route.abort();
  });
  await page.goto("/docs/reference");
  for (const [id, title] of [
    ["endpoint-get-control-v1-projects-project-id-incoming-sources", "List project incoming sources"],
    ["endpoint-get-control-v1-projects-project-id-alerts", "Read failure alert preferences"],
  ]) {
    await expect(page.locator(`details[id="${id}"] summary`).filter({ hasText: title })).toBeVisible();
  }
});
