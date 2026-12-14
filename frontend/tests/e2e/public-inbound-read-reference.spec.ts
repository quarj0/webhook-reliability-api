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
    ["endpoint-get-api-v1-routes-id", "Read an event routing rule"],
    ["endpoint-get-api-v1-reference-bindings-id", "Read a trusted reference binding"],
    ["endpoint-get-api-v1-inbound-events-id", "Read an incoming event"],
  ]) {
    await expect(page.locator(`details[id="${id}"] summary`).filter({ hasText: title })).toBeVisible();
  }
});
