import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { expect, test, type BrowserContext, type Locator, type Page } from "@playwright/test";

const project = "11111111-1111-4111-8111-111111111111";
const workspace = "22222222-2222-4222-8222-222222222222";
const actor = "70ab5928-40d4-4d30-8f20-9f75851fc912";

async function session(context: BrowserContext) {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || "replacement-dashboard-test-only-session-secret-123456789";
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(secret).digest(), iv);
  const payload = JSON.stringify({
    version: 1, token: "whrctl_fixture_not_a_real_token", expiresAt: Date.now() + 600_000,
  });
  const body = Buffer.concat([cipher.update(payload), cipher.final()]);
  await context.addCookies([{ name: "hookstride_web_session", value: Buffer.concat([iv,cipher.getAuthTag(),body]).toString("base64url"),
    url: "http://127.0.0.1:3213", httpOnly: true }]);
}

async function assertTopCenter(page: Page, toast: Locator) {
  await expect(toast).toBeVisible();
  await expect.poll(async () => {
    const box = await toast.boundingBox();
    if (!box) return false;
    const viewport = page.viewportSize()!;
    return Math.abs(box.x + box.width / 2 - viewport.width / 2) <= 1 &&
      box.x >= 15 && box.x + box.width <= viewport.width - 15 &&
      box.y >= 0 && box.y <= 30 && box.y + box.height < viewport.height / 2;
  }).toBe(true);
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
}

for (const viewport of [{ width: 1366, height: 768 }, { width: 320, height: 740 }]) {
  test(`restored Testing dashboard toast is centered and dismissible at ${viewport.width}px`, async ({ page, context }) => {
    await session(context);
    await page.setViewportSize(viewport);
    await page.emulateMedia({ colorScheme: viewport.width < 400 ? "light" : "dark" });
    await page.goto("/dashboard-test?mode=testing&section=test-studio");
    await page.getByRole("textbox", { name: "JSON event payload" }).fill("{broken");
    await page.getByRole("button", { name: "Dispatch Signed Test Event" }).click();
    const toast = page.getByTestId("dashboard-toast");
    await expect(toast.getByRole("status")).toContainText("Invalid JSON Payload");
    await assertTopCenter(page, toast);
    await toast.getByRole("button", { name: "Dismiss notification" }).click();
    await expect(toast).toHaveCount(0);
  });

  test(`live dashboard shell toast is centered and expires at ${viewport.width}px`, async ({ page, context }) => {
    await session(context);
    await page.setViewportSize(viewport);
    await page.emulateMedia({ colorScheme: viewport.width < 400 ? "light" : "dark" });
    await page.addInitScript(() => Object.defineProperty(navigator, "clipboard", {
      configurable: true, value: { writeText: () => Promise.reject(new Error("Clipboard denied by fixture")) },
    }));
    await page.route("**/api/dashboard/delivery-stream**", route => route.fulfill({ status: 204 }));
    await page.route("**/api/dashboard/allowance**", route => route.fulfill({ status: 503, json: {} }));
    await page.route("**/api/dashboard/live**", route => {
      expect(route.request().method()).toBe("GET");
      const section = new URL(route.request().url()).searchParams.get("section");
      if (section) return route.fulfill({ json: { results: [], count: 0 } });
      return route.fulfill({ json: {
        user: { id: actor, public_id: actor, email: "fixture@example.invalid" },
        memberships: [{ account_id: workspace, account_name: "Toast fixture", role: "owner" }],
        projects: [{ id: project, account_id: workspace, account_name: "Toast fixture", name: "Toast project",
          slug: "toast-project", environment: "production", role: "owner", is_active: true }],
        capabilities: { create: true, deletion: true },
      } });
    });
    await page.goto("/dashboard?mode=production&section=projects");
    await page.getByRole("button", { name: "Copy project ID for Toast project" }).click();
    const toast = page.getByTestId("dashboard-toast");
    await expect(toast.getByRole("status")).toContainText("Clipboard Unavailable");
    await assertTopCenter(page, toast);
    // The existing timeout must still remove the notice without covering the header permanently.
    await expect(toast).toHaveCount(0, { timeout: 6000 });
  });

  test(`shared application toast provider is centered and bounded at ${viewport.width}px`, async ({ page }) => {
    await page.setViewportSize(viewport);
    await page.emulateMedia({ reducedMotion: "reduce" });
    // This uses the actual globally mounted provider through the existing login-error path.
    await page.goto("/login?google_error=Sign-in%20could%20not%20be%20completed.");
    const toast = page.locator("[data-rht-toaster] > div > div");
    await expect(toast.getByRole("alert")).toContainText("Sign-in could not be completed.");
    await assertTopCenter(page, toast);
    await expect(toast).toHaveCount(0, { timeout: 8000 });
  });
}
