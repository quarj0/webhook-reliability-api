import { expect, test } from "@playwright/test";

test("public reference shows read-only incoming webhook operations", async ({ page }) => {
  await page.route("**/*", (route) => {
    if (new URL(route.request().url()).origin === "http://127.0.0.1:3211") {
      return route.continue();
    }
    return route.abort();
  });
  await page.goto("/docs/reference");
  for (const [id, title, availability] of [
    ["incoming-route-lifecycle", "List routing rules with revisions", "no standalone GET detail route"],
    ["incoming-bindings", "List reference bindings", "does not expose a v2 binding detail/delete route"],
  ]) {
    const card = page.locator(`details#endpoint-get-control-v2-projects-project-id-${id}`);
    const summary = card.locator("summary").filter({ hasText: title });
    await expect(summary).toBeVisible();
    await summary.click();
    await expect(card.locator(".auth-badge")).toHaveText("Control token");
    await expect(card.locator(".endpoint-overview p")).toContainText(availability);
  }
  await expect(page.locator("details#endpoint-get-api-v1-inbound-events-id")).toHaveCount(0);
});
