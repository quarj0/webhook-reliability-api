import { expect, test } from "@playwright/test";

test("production reference documents read-only account destination and delivery operations", async ({ page }) => {
  await page.route("**/*", (route) => {
    if (new URL(route.request().url()).origin === "http://127.0.0.1:3211") {
      return route.continue();
    }
    return route.abort();
  });
  await page.goto("/docs/reference");
  for (const [id, title] of [
    ["destinations", "List destinations"],
    ["destinations-destination-id", "Destination details"],
  ]) {
    const card = page.locator(`details#endpoint-get-control-v2-projects-project-id-${id}`);
    const summary = card.locator("summary").filter({ hasText: title });
    await expect(summary).toBeVisible();
    await summary.click();
    await expect(card.locator(".auth-badge")).toHaveText("Control token");
  }
  const stats = page.locator("details#endpoint-get-api-v2-stats");
  await stats.locator("summary").filter({ hasText: "Delivery statistics" }).click();
  await expect(stats.locator(".auth-badge")).toHaveText("Project key");
  await expect(stats.locator(".endpoint-overview p")).toContainText(
    "Control-token alternative: GET /control/v2/projects/{project_id}/delivery-stats/ (workspace member)",
  );
});
