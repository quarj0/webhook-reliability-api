import { expect, test } from "@playwright/test";

const frontend =
  process.env.HOOKSTRIDE_LIVE_FRONTEND_URL ??
  "https://hookstride-dev.quarjoba.workers.dev";
const backend =
  process.env.HOOKSTRIDE_LIVE_BACKEND_URL ?? "https://api-dev.hookstride.com";

test.describe("Deployed development smoke — no email or test data", () => {
  test("Django health and readiness are healthy", async ({ request }) => {
    for (const [path, expected] of [
      ["/health/", "ok"],
      ["/ready/", "ready"],
    ] as const) {
      const response = await request.get(backend + path, { timeout: 25_000 });
      expect(response.status(), path + ": HTTP " + response.status()).toBe(200);
      expect(response.headers()["content-type"]).toMatch(/json/);
      const data = (await response.json()) as {
        status?: string;
        checks?: Record<string, unknown>;
      };
      expect(data.status, path).toBe(expected);
      if (path === "/ready/") {
        expect(data.checks?.database, "Database must be ready").toBe(true);
        expect(data.checks?.cache, "Redis cache must be ready").toBe(true);
      }
    }
  });

  test("public API metadata requires authentication", async ({ request }) => {
    // Safe GET requests only. No API keys, emails, or event submissions.
    for (const path of ["/control/v1/projects/", "/api/v1/project/"]) {
      const response = await request.get(backend + path, {
        timeout: 25_000,
        maxRedirects: 0,
      });
      expect(
        [401, 403],
        path + " unexpectedly returned HTTP " + response.status(),
      ).toContain(response.status());
    }
  });

  test("public pages and static assets respond successfully", async ({
    request,
  }) => {
    for (const path of [
      "/",
      "/login",
      "/docs",
      "/how-it-works",
      "/privacy",
      "/terms",
      "/support",
    ]) {
      const response = await request.get(frontend + path, { timeout: 25_000 });
      expect(
        response.status(),
        path + " returned HTTP " + response.status(),
      ).toBe(200);
      expect(response.headers()["content-type"], path).toMatch(/html/);
    }
    for (const asset of ["/mark.svg"]) {
      const response = await request.get(frontend + asset, { timeout: 25_000 });
      expect(
        response.status(),
        asset + " returned HTTP " + response.status(),
      ).toBe(200);
      expect(
        (await response.body()).byteLength,
        asset + " is empty",
      ).toBeGreaterThan(40);
    }
  });

  test("unauthenticated dashboard redirects to sign-in", async ({ page }) => {
    await page.goto("/dashboard", { waitUntil: "domcontentloaded" });
    await expect(page).toHaveURL(/\/login(?:\?|$)/);
    await expect(
      page.getByRole("heading", { name: "Sign in to your workspace" }),
    ).toBeVisible();
  });

  test("public pages have headings and no horizontal overflow", async ({
    page,
  }, testInfo) => {
    const widths = testInfo.project.name.startsWith("mobile")
      ? [320, 360, 390, 430]
      : [1024, 1440];
    for (const width of widths) {
      await page.setViewportSize({ width, height: 844 });
      for (const route of ["/", "/login", "/docs", "/how-it-works"]) {
        const response = await page.goto(route, {
          waitUntil: "domcontentloaded",
        });
        expect(response?.status(), route + " at " + width + "px").toBe(200);
        await expect(
          page.locator("h1").first(),
          route + " heading",
        ).toBeVisible();
        const viewport = await page
          .locator('meta[name="viewport"]')
          .first()
          .getAttribute("content");
        expect(viewport, route + " viewport meta").toContain(
          "width=device-width",
        );
        // On mobile, innerWidth can grow with the overflowing document.
        // Compare against the real configured device width instead.
        await expect
          .poll(
            async () =>
              page.evaluate(() => document.documentElement.scrollWidth),
            {
              timeout: 10_000,
              message: route + " overflow at " + width + "px",
            },
          )
          .toBeLessThanOrEqual(width + 3);
      }
    }
  });

  test("deployed frontend loads its compiled styles", async ({ page }) => {
    await page.goto("/", { waitUntil: "domcontentloaded" });
    await expect(page.locator(".site-nav")).toHaveCSS("display", "flex");
    await expect(page.locator(".hero-grid")).toHaveCSS("display", "grid");
    const headerPosition =
      (page.viewportSize()?.width ?? 1024) <= 750 ? "relative" : "sticky";
    await expect(page.locator(".site-header")).toHaveCSS("position", headerPosition);
    await expect(page.locator("#pricing .plan-feature-list").first()).toHaveCSS("display", "grid");
    await page.goto("/login", { waitUntil: "domcontentloaded" });
    await expect(page.locator(".auth-intro h1")).toHaveCSS("font-weight", "700");
    await page.goto("/docs", { waitUntil: "domcontentloaded" });
    await expect(page.locator(".docs-app .sidebar")).toHaveCSS("background-color", "rgb(23, 37, 50)");
  });

  test("theme toggle persists between pages", async ({ page }) => {
    await page.goto("/login", { waitUntil: "domcontentloaded" });
    const toggle = page
      .getByRole("button", { name: /switch to dark mode/i })
      .first();
    await expect(toggle).toBeVisible();
    await toggle.click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.goto("/docs", { waitUntil: "domcontentloaded" });
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  });
});
