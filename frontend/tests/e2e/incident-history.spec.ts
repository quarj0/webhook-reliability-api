import { expect, test } from "@playwright/test";

test("missing independent monitoring is explicitly unavailable", async ({ page }) => {
  await page.route("**/api/public-incident-history", async route => {
    await route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify({ available: false, checked_at: null, services: {}, incidents: [] }),
    });
  });
  await page.goto("/status");
  await expect(page.getByRole("heading", { name: "Independent incident history" })).toBeVisible();
  await expect(page.getByText(/historical monitoring is not available yet/i)).toBeVisible();
  await expect(page.getByText(/99\.9% uptime|100% uptime/i)).toHaveCount(0);
});

test("independent history distinguishes observed coverage and unresolved incidents", async ({ page }) => {
  await page.route("**/api/public-incident-history", async route => {
    const services = {
      frontend: { current: "up", coverage_percent: 100, availability_percent: 99.32 },
      api: { current: "down", coverage_percent: 80, availability_percent: null },
      readiness: { current: "unknown", coverage_percent: 0, availability_percent: null },
      delivery: { current: "up", coverage_percent: 100, availability_percent: 98.10 },
    };
    await route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify({
        available: true, checked_at: "2026-11-08T15:00:00Z", services,
        incidents: [{ service: "api", opened_at: "2026-11-08T14:30:00Z", resolved_at: null }],
        internal_host: "NOT_SHOWN", secret: "NOT_SHOWN",
      }),
    });
  });
  await page.goto("/status");
  const section = page.getByRole("region", { name: "Independent incident history" });
  await expect(section).toContainText("99.32% observed");
  await expect(section).toContainText("Insufficient data");
  await expect(section).toContainText("Unresolved in the latest history");
  await expect(page.getByText("NOT_SHOWN")).toHaveCount(0);
  await page.setViewportSize({ width: 375, height: 812 });
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - innerWidth,
  );
  expect(overflow).toBeLessThanOrEqual(3);
});
