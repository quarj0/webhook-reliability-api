import { expect, test } from "@playwright/test";

test("documentation search does not hide a directly selected endpoint", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto("/docs");
  const search = page.locator("#endpoint-search");
  await search.fill("no-matching-operation-xyz");
  await expect(page.locator("#endpoint-count")).toHaveText("0 endpoints");
  const id = "endpoint-patch-control-v2-projects-project-id-alerts";
  await page.locator(".nav-endpoint[href='#" + id + "']").click();
  await expect(page.locator("#" + id)).toBeVisible();
  await expect(page.locator("#" + id)).toHaveJSProperty("open", true);
  await expect(search).toHaveValue("");
});

test("integration links resolve and open the existing documentation cards", async ({ page }) => {
  await page.goto("/integrations");
  const fragments = await page.locator('a[href^="/docs#"]').evaluateAll(links =>
    links.map(link => (link as HTMLAnchorElement).hash.slice(1)));
  await page.goto("/docs");
  for (const id of new Set(fragments)) expect(await page.locator("[id=" + JSON.stringify(id) + "]").count(), id).toBe(1);
  await page.goto("/docs#endpoint-post-control-v2-projects-project-id-destinations-destination-id-delivery");
  await expect(page.locator("#endpoint-post-control-v2-projects-project-id-destinations-destination-id-delivery")).toHaveJSProperty("open", true);
});

test("the public quickstart distinguishes event acceptance from delivery", async ({ page }) => {
  await page.goto("/docs#quickstart");
  const quickstart = page.locator("#quickstart");
  await expect(quickstart.getByRole("heading", { name: "Send your first signed webhook" })).toBeVisible();
  await expect(quickstart.locator("#guide-quickstart-curl")).toContainText("/api/v2/events/");
  await expect(quickstart.locator("#guide-quickstart-curl")).toContainText("Bearer $HOOKSTRIDE_API_KEY");
  await expect(quickstart.getByRole("link", { name: "verify the signature" })).toHaveAttribute("href", "#receive-webhooks");
  await expect(quickstart.getByRole("link", { name: "Delivery Logs" })).toBeVisible();
  await expect(quickstart).toContainText("HTTP 2xx attempt");
});

test("public CLI installation selects latest published dual-version release without claiming production v2", async ({ page }) => {
  await page.goto("/docs#cli-console");
  const guide = page.locator("#cli-console");
  await expect(guide.locator("#guide-cli-install")).toHaveText("uv tool install hookstride-cli");
  await expect(guide).toContainText("uv tool upgrade hookstride-cli");
  await expect(guide).toContainText("optionally pin hookstride-cli==1.2.0");
  await expect(guide).toContainText("CLI 1.2.0 defaults to API v1 for production and API v2");
  await expect(guide).toContainText("hookstride --env dev --api-version v2 status");
  await expect(guide).toContainText("does not switch versions on errors");
  await expect(guide.locator("#guide-cli-commands")).toContainText("hookstride --env production projects list");
});
