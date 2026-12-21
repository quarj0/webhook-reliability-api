import { expect, test } from "@playwright/test";

test("public reference shows read-only incoming webhook operations", async ({ page }) => {
  await page.route("**/*", (route) => {
    if (new URL(route.request().url()).origin === "http://127.0.0.1:3211") {
      return route.continue();
    }
    return route.abort();
  });
  await page.goto("/docs/reference");
  for (const [id, title] of [
    ["endpoint-get-control-v2-projects-project-id-incoming-route-lifecycle", "List routing rules with revisions"],
    ["endpoint-get-control-v2-projects-project-id-incoming-bindings", "List reference bindings"],
    ["endpoint-get-control-v2-projects-project-id-incoming-sources", "Check incoming source capabilities"],
  ]) {
    await expect(page.locator(`details[id="${id}"] summary`).filter({ hasText: title })).toBeVisible();
  }
});
