import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

test("documentation search does not hide a directly selected endpoint", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto("/docs");
  const search = page.locator("#endpoint-search");
  await search.fill("no-matching-operation-xyz");
  await expect(page.locator("#endpoint-count")).toHaveText("0 endpoints");
  const id = "endpoint-patch-control-v1-projects-project-id-alerts";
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
  await page.goto("/docs#endpoint-put-api-v1-destinations-id-delivery");
  await expect(page.locator("#endpoint-put-api-v1-destinations-id-delivery")).toHaveJSProperty("open", true);
});

test("the public quickstart distinguishes event acceptance from delivery", async ({ page }) => {
  await page.goto("/docs#quickstart");
  const quickstart = page.locator("#quickstart");
  await expect(quickstart.getByRole("heading", { name: "Send your first signed webhook" })).toBeVisible();
  await expect(quickstart.locator("#guide-quickstart-curl")).toContainText("/api/v1/events/");
  await expect(quickstart.locator("#guide-quickstart-curl")).toContainText("Bearer $HOOKSTRIDE_API_KEY");
  await expect(quickstart.getByRole("link", { name: "verify the signature" })).toHaveAttribute("href", "#receive-webhooks");
  await expect(quickstart.getByRole("link", { name: "Delivery Logs" })).toBeVisible();
  await expect(quickstart).toContainText("HTTP 2xx attempt");
});

test("published catalogs agree and document the two supported routing contracts", () => {
  const frontend = readFileSync(new URL("../../src/data/api-catalog.json", import.meta.url), "utf8");
  const backend = readFileSync(new URL("../../../apps/webhooks/docs_catalog.json", import.meta.url), "utf8");
  expect(frontend).toBe(backend);
  const { endpoints } = JSON.parse(frontend) as {
    endpoints: Array<{ method: string; path: string; body: unknown; status: number }>;
  };
  const byOperation = new Map(endpoints.map(op => [op.method + " " + op.path, op]));
  expect(byOperation.size).toBe(endpoints.length);
  expect(byOperation.has("DELETE /control/v1/projects/{project_id}/billing/renewal/")).toBe(false);
  const path = "/control/v1/projects/{project_id}/incoming/";
  expect(byOperation.get("GET " + path + "routes/")?.status).toBe(200);
  expect(byOperation.get("POST " + path + "routes/")?.body).toMatchObject({ match_path: "data.status", match_value: "paid" });
  expect(byOperation.get("POST " + path + "routes/")?.body).not.toHaveProperty("conditions");
  expect(byOperation.get("POST " + path + "condition-routes/")?.body).toHaveProperty("conditions.mode", "all");
});

test("direct links open the documented typed routing operation", async ({ page }) => {
  const id = "endpoint-post-control-v1-projects-project-id-incoming-condition-routes";
  await page.goto("/docs#" + id);
  const card = page.locator("#" + id);
  await expect(card).toHaveJSProperty("open", true);
  await expect(card).toContainText("advanced_conditions");
});
