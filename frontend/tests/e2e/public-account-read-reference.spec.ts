import { expect, test } from "@playwright/test";

test("production reference documents read-only account destination and delivery operations", async ({ page }) => {
  await page.route("**/*", (route) => {
    if (new URL(route.request().url()).origin === "http://127.0.0.1:3211") {
      return route.continue();
    }
    return route.abort();
  });
  await page.goto("/docs/reference");
  // Management uses its own control token; data-plane metrics use a project key.
  for (const [id, title, credential] of [
    ["endpoint-get-control-v2-projects-project-id-destinations", "List destinations", "Control token"],
    ["endpoint-get-control-v2-projects-project-id-destinations-destination-id", "Destination details", "Control token"],
    ["endpoint-get-api-v2-stats", "Delivery statistics", "Project key"],
  ]) {
    const card = page.locator(`details#${id}`);
    const summary = card.locator("summary").filter({ hasText: title });
    await expect(summary).toBeVisible();
    await summary.click();
    await expect(card.locator(".auth-badge")).toHaveText(credential);
  }
});
