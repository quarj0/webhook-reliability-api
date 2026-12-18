import { expect, test } from "@playwright/test";

test("production reference documents read-only account destination and delivery operations", async ({ page }) => {
  await page.route("**/*", (route) => {
    if (new URL(route.request().url()).origin === "http://127.0.0.1:3211") {
      return route.continue();
    }
    return route.abort();
  });
  await page.goto("/docs/reference");
  // The project-key card documents the equivalent control-token operation.
  for (const [id, title, path] of [
    ["endpoints", "List endpoints", "destinations/"],
    ["endpoints-id", "Endpoint details", "destinations/{destination_id}/"],
    ["stats", "Delivery statistics", "delivery-stats/"],
  ]) {
    const card = page.locator(`details#endpoint-get-api-v1-${id}`);
    const summary = card.locator("summary").filter({ hasText: title });
    await expect(summary).toBeVisible();
    await summary.click();
    const description = card.locator(".endpoint-overview p");
    await expect(description).toBeVisible();
    await expect(description).toContainText(
      `Control-token alternative: GET /control/v2/projects/{project_id}/${path} (workspace member`,
    );
  }
});
