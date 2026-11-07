import { expect, test } from "@playwright/test";

const projectId = "00000000-0000-0000-0000-000000000020";
const sourceId = "00000000-0000-0000-0000-000000000021";
const base = "/api/support/projects/" + projectId + "/connections";

test("support connection and diagnostics APIs require a signed-in project", async ({ page }) => {
  await page.goto("/docs");
  const listing = await page.request.get(base);
  expect(listing.status()).toBe(401);
  const diagnostics = await page.request.get(
    "/api/support/diagnostics?project_id=" + projectId,
  );
  expect(diagnostics.status()).toBe(401);
  const source = await page.request.get(base + "/" + sourceId);
  expect(source.status()).toBe(401);
});

test("support connection writes require same-origin confirmation requests", async ({ page }) => {
  await page.goto("/docs");
  const created = await page.request.post(base, {
    data: { name: "Receiver", provider: "custom", routing: "rules" },
  });
  expect(created.status()).toBe(403);
  const updated = await page.request.patch(base + "/" + sourceId, {
    data: { name: "Changed" },
  });
  expect(updated.status()).toBe(403);
  const removed = await page.request.delete(base + "/" + sourceId);
  expect(removed.status()).toBe(403);
});

test("production HTTP cannot submit support writes, regardless of input", async ({ page }) => {
  await page.goto("/docs");
  const invalidProject = await page.request.get("/api/support/projects/not-a-project/connections");
  expect(invalidProject.status()).toBe(400);
  const invalidDiagnostic = await page.request.get("/api/support/diagnostics?project_id=nope");
  expect(invalidDiagnostic.status()).toBe(400);
  // Playwright serves the production build over localhost HTTP.
  // The deployed production origin guard correctly rejects non-HTTPS writes,
  // even from a same-origin browser, before it evaluates body fields.
  const invalidCreate = await page.evaluate(async (endpoint) => {
    const response = await fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: "Receiver", provider: "custom", routing: "rules",
        signing_secret: "must-not-be-passed",
      }),
    });
    return response.status;
  }, base);
  expect(invalidCreate).toBe(403);
  const invalidUpdate = await page.evaluate(async (endpoint) => {
    const response = await fetch(endpoint, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ signing_secret: "must-not-be-passed" }),
    });
    return response.status;
  }, base + "/" + sourceId);
  expect(invalidUpdate).toBe(403);
});
