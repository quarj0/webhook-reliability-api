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
    ["endpoint-get-control-v2-projects-project-id-incoming-sources", "Check incoming source capabilities"],
    ["endpoint-get-control-v2-projects-project-id-alerts", "Read failure alert preferences"],
  ]) {
    const card = page.locator(`details#${id}`);
    const summary = card.locator("summary").filter({ hasText: title });
    await expect(summary).toBeVisible();
    await summary.click();
    await expect(card.locator(".auth-badge")).toHaveText("Control token");
    if (id.endsWith("incoming-sources")) {
      await expect(card.locator(".endpoint-overview p")).toContainText("List project-owned incoming sources");
    }
  }
});
