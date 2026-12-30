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
  "/", "/pricing", "/how-it-works", "/integrations", "/docs", "/docs/reference",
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
  await expect(page.getByRole("region", { name: /Illustrative delivery flow/ })).toBeVisible();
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
  await expect(page.getByRole("link", { name: "deployed v1 documentation" })).toHaveAttribute("href", "https://api.hookstride.com/docs/");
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
  await expect(page.getByRole("heading", {name: /provider catalog/})).toBeVisible();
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

test("API reference uses canonical v2 paths and control-token configuration snippets", async ({ page }) => {
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    return url.hostname === "127.0.0.1" ? route.continue() : route.abort();
  });
  await page.goto("/docs/reference", { waitUntil: "domcontentloaded" });
  await expect(page.locator("#legacy")).toHaveCount(0);
  await expect(page.locator("[data-endpoint-card] summary").filter({ hasText: /\/(api|control|ingest)\/v1\// })).toHaveCount(0);
  const delivery = page.locator("#endpoint-post-control-v2-projects-project-id-destinations-destination-id-delivery");
  await delivery.locator("summary").click();
  await expect(delivery.locator(".auth-badge")).toHaveText("Control token");
  await expect(delivery.locator('[data-snippet="curl"]')).toContainText("$HOOKSTRIDE_CONTROL_TOKEN");
  await expect(delivery.locator('[data-snippet="curl"]')).toContainText("/control/v2/projects/{project_id}/destinations/{destination_id}/delivery/");
  const event = page.locator("#endpoint-post-api-v2-events");
  await event.locator("summary").click();
  await expect(event.locator(".auth-badge")).toHaveText("Project key");
  await page.goto("/docs", { waitUntil: "domcontentloaded" });
  const reference = page.getByRole("link", { name: "Register a trusted reference →", exact: true });
  await expect(reference).toHaveAttribute("href", "#endpoint-post-control-v2-projects-project-id-incoming-bindings");
  await expect(page.locator("#endpoint-post-control-v2-projects-project-id-incoming-bindings")).toHaveCount(1);
});

test("public pages follow OS theme until explicit choice and restore non-public default", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/", { waitUntil: "domcontentloaded" });
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.getByRole("button", { name: "Switch to light mode" })).toBeVisible();
  const footerTextContrast = () => page.getByText("Hookstride — Bidirectional webhook delivery & replay.", { exact: true }).evaluate(element => {
    function luminance(color: string) {
      const rgb = color.match(/\d+(?:\.\d+)?/g)!.slice(0, 3).map(Number);
      const linear = rgb.map(value => {
        const channel = value / 255;
        return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
    }
    const text = luminance(getComputedStyle(element).color);
    const background = luminance(getComputedStyle(element.closest("footer")!).backgroundColor);
    return (Math.max(text, background) + 0.05) / (Math.min(text, background) + 0.05);
  });
  await expect.poll(footerTextContrast).toBeGreaterThanOrEqual(4.5);
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();
  await page.emulateMedia({ colorScheme: "light" });
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await expect.poll(footerTextContrast).toBeGreaterThanOrEqual(4.5);
  await page.emulateMedia({ colorScheme: "dark" });
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByRole("link", { name: "Explore docs" }).click();
  await expect(page).toHaveURL(/\/docs$/);
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.goto("/");
  await page.getByRole("link", { name: "Sign in", exact: true }).first().click();
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByRole("button", { name: "Switch to light mode" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.emulateMedia({ colorScheme: "light" });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
});

test("public action controls, method labels and horizontal code examples remain readable and keyboard reachable", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  for (const colorScheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme });
    await page.goto("/", { waitUntil: "domcontentloaded" });
    await expect(page.locator("html")).toHaveAttribute("data-theme", colorScheme);
    for (const action of [
      page.getByRole("link", { name: "Get started", exact: false }).first(),
      page.getByRole("link", { name: "Start building free" }),
    ]) {
      const contrast = await action.evaluate(element => {
        const ctx = document.createElement("canvas").getContext("2d")!;
        function luminance(color: string) {
          ctx.clearRect(0, 0, 1, 1);
          ctx.fillStyle = color;
          ctx.fillRect(0, 0, 1, 1);
          const linear = [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3).map(value => {
            const channel = value / 255;
            return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
          });
          return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
        }
        const style = getComputedStyle(element);
        const text = luminance(style.color), background = luminance(style.backgroundColor);
        return (Math.max(text, background) + 0.05) / (Math.min(text, background) + 0.05);
      });
      expect(contrast).toBeGreaterThanOrEqual(4.5);
    }
    const example = page.locator("main pre").first();
    await expect(example).toHaveAttribute("tabindex", "0");
    await example.focus();
    await expect(example).toBeFocused();
    await page.goto("/docs/reference");
    const methods = page.locator("[data-endpoint-card] summary :is(.method-get, .method-post, .method-patch, .method-delete)");
    await expect(methods.first()).toBeVisible();
    for (const badge of await methods.all()) {
      const ratio = await badge.evaluate(element => {
        const lum = (color: string) => {
          const rgb = color.match(/\d+(?:\.\d+)?/g)!.slice(0, 3).map(Number);
          const channels = rgb.map(value => {
            const channel = value / 255;
            return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
          });
          return channels[0] * 0.2126 + channels[1] * 0.7152 + channels[2] * 0.0722;
        };
        const s = getComputedStyle(element), text = lum(s.color), bg = lum(s.backgroundColor);
        return (Math.max(text, bg) + 0.05) / (Math.min(text, bg) + 0.05);
      });
      expect(ratio).toBeGreaterThanOrEqual(4.5);
    }
    await page.goto("/docs");
    const docExample = page.locator("pre.guide-code").first();
    await expect(docExample).toHaveAttribute("tabindex", "0");
    await docExample.focus();
    await expect(docExample).toBeFocused();
    await page.goto("/compare");
    const matrix = page.getByRole("region", { name: "Capability comparison table (scroll horizontally)" });
    await matrix.focus();
    await expect(matrix).toBeFocused();
  }
});
