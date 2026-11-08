import { expect, test } from "@playwright/test";

const checked = "2026-11-08T12:00:00.000Z";

test("public service status is honest about its limits", async ({ page }) => {
  let state = "operational";
  await page.route("**/api/public-status", async route => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: state, checked_at: checked }),
    });
  });

  await page.goto("/status");
  await expect(page.getByRole("heading", { name: "Hookstride service status" })).toBeVisible();
  const card = page.getByRole("region", { name: "Current operational status" });
  await expect(card.getByRole("status")).toContainText("Operational");
  await expect(card).not.toContainText("delivery worker");
  await expect(card).not.toContainText("dependencies");
  await expect(card).toContainText("8 Nov 2026");
  await expect(page.getByText(/Operational means the service checks needed for event acceptance/i)).toBeVisible();
  await expect(page.getByRole("link", { name: /Report an incident/ })).toHaveAttribute(
    "href", "/support?topic=technical",
  );

  state = "degraded";
  await card.getByRole("button", { name: "Check again" }).click();
  await expect(card.getByRole("status")).toContainText("Degraded");
  await page.setViewportSize({ width: 375, height: 812 });
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(overflow).toBeLessThanOrEqual(3);
});

test("status page fails closed when a probe fails or returns malformed data", async ({ page }) => {
  await page.route("**/api/public-status", async route => {
    await route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify({ status: "green", checked_at: checked, internal: "hidden" }),
    });
  });
  await page.goto("/status");
  const card = page.getByRole("region", { name: "Current operational status" });
  await expect(card.getByRole("status")).toContainText("Status unavailable");
  await expect(page.getByText("hidden")).toHaveCount(0);
});

test("public status API returns a bounded shape and does not expose dependencies", async ({ request }) => {
  const result = await request.get("/api/public-status");
  expect(result.status()).toBe(200);
  expect(result.headers()["cache-control"]).toContain("no-store");
  const payload = await result.json() as Record<string, unknown>;
  expect(["operational", "degraded", "unavailable"]).toContain(payload.status);
  expect(typeof payload.checked_at).toBe("string");
  // A failed probe may include a bounded, non-sensitive diagnostic reason.
  expect(Object.keys(payload).sort()).toEqual(
    payload.reason ? ["checked_at", "reason", "status"] : ["checked_at", "status"],
  );
  if (payload.reason) {
    expect([
      "unrecognized_site",
      "configuration_mismatch",
      "backend_request_failed",
      "backend_response_invalid",
      "backend_unexpected_status",
    ]).toContain(payload.reason);
  }
  expect(JSON.stringify(payload)).not.toContain("https://api.");
});
