import { expect, test } from "@playwright/test";

// Local test machines may already have a system Chromium. Hosted CI can keep
// the normal Playwright-installed browser.
if (process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE) {
  test.use({
    launchOptions: {
      executablePath: process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE,
    },
  });
}

const publicRoutes = [
  "/", "/how-it-works", "/integrations", "/docs", "/docs/reference",
  "/docs/performance", "/security", "/support", "/compare",
  "/compare/build-vs-buy", "/compare/svix", "/compare/hookdeck",
  "/compare/hook0", "/use-cases", "/use-cases/saas-webhooks",
  "/use-cases/incoming-webhooks", "/use-cases/booking-order-payment-events",
  "/tools", "/tools/webhook-signature-generator", "/tools/webhook-signature-verifier",
  "/tools/webhook-payload-validator", "/tools/webhook-retry-calculator",
  "/tools/idempotency-key-generator", "/guides/at-least-once-delivery-and-idempotency",
  "/terms", "/privacy", "/billing-policy", "/acceptable-use", "/cookies",
  "/data-processing", "/subprocessors", "/security-policy",
];

test("public pages survive the homepage and navigation update", async ({ request }) => {
  for (const path of publicRoutes) {
    const response = await request.get(path);
    expect(response.status(), path).toBe(200);
  }
  const sitemap = await (await request.get("/sitemap.xml")).text();
  expect(sitemap.match(/https:\/\/hookstride\.com\/compare\/hook0</g)).toHaveLength(1);
  for (const path of publicRoutes) {
    expect(sitemap, path).toContain("https://hookstride.com" + path + "<");
  }
});

test("new homepage keeps public navigation and docs reachable", async ({ page }) => {
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    return url.hostname === "127.0.0.1" ? route.continue() : route.abort();
  });
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto("/", { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("heading", { level: 1 })).toContainText("for both directions");
  await expect(page.getByRole("img", { name: /Illustrative delivery flow/ })).toBeVisible();
  await expect(page.locator("#native-sources-heading")).toContainText("100+");
  await expect(page.locator("#pricing")).toBeVisible();
  await expect(page.locator("#build-vs-buy")).toContainText("Compare build vs. buy");
  await expect(page.locator("#compare").getByRole("link", { name: "Hook0", exact: true }))
    .toHaveAttribute("href", "/compare/hook0");
  const nav = page.getByRole("navigation", { name: "Main navigation" });
  await nav.locator("summary").filter({ hasText: /^Product$/ }).click();
  await expect(nav.getByRole("link", { name: /Detailed comparisons/ })).toBeVisible();
  await page.keyboard.press("Escape");
  await nav.locator("summary").filter({ hasText: /^Developers$/ }).click();
  await expect(nav.getByRole("link", { name: /API v2 Reference/ })).toBeVisible();
  await expect(nav.getByRole("link", { name: /Intake performance/ })).toBeVisible();
  await nav.getByRole("link", { name: /Documentation Guides/ }).click();
  await expect(page).toHaveURL(/\/docs$/);
  await page.getByRole("navigation", { name: "Documentation sections" })
    .getByRole("link", { name: "API key scopes", exact: true }).click();
  await expect(page.locator("#api-key-scopes")).toContainText("Full project access");
  await expect(page.locator("#api-key-scopes")).toContainText("scope catalog alone does not enable it");
  await expect(page.locator("#api-key-scopes tbody tr")).toHaveCount(13);
  await page.goto("/docs/reference", { waitUntil: "domcontentloaded" });
  await expect(page.locator("#endpoint-search")).toBeVisible();
});

test("homepage fits mobile and honors reduced motion and dark theme", async ({ page }) => {
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    return url.hostname === "127.0.0.1" ? route.continue() : route.abort();
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/", { waitUntil: "domcontentloaded" });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
  const duplicateSources = page.locator('[aria-label="Featured source catalog entries"] [aria-hidden="true"]').filter({
    hasText: /Stripe/,
  });
  await expect(duplicateSources).toBeHidden();
  const nav = page.getByRole("navigation", { name: "Main navigation" });
  await nav.locator("summary").filter({ hasText: /^Developers$/ }).click();
  await expect(nav.getByRole("link", { name: /Documentation Guides/ })).toBeVisible();
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Switch to dark mode" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.reload({ waitUntil: "domcontentloaded" });
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
});
