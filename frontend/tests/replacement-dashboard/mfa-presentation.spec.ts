import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { expect, test } from "@playwright/test";

if (process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE) {
  test.use({ launchOptions: { executablePath: process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE } });
}

test("standalone MFA matches the source presentation and accepts a recovery code", async ({ page, context, baseURL }) => {
  const destination = "/app/invitations/accept/?token=fixture_invite_only_1234";
  const posts: unknown[] = [];
  await page.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1") return route.abort();
    if (url.pathname === "/api/auth/mfa/status") return route.fulfill({ json: { pending: true } });
    if (url.pathname === "/api/auth/mfa/recovery") return route.fulfill({ json: { available: false } });
    if (url.pathname === "/api/auth/mfa/complete") {
      expect(route.request().method()).toBe("POST");
      posts.push(route.request().postDataJSON());
      const secret = process.env.HOOKSTRIDE_SESSION_SECRET || "replacement-dashboard-test-only-session-secret-123456789";
      const iv = randomBytes(12);
      const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(secret).digest(), iv);
      const encrypted = Buffer.concat([cipher.update(JSON.stringify({version: 1, token: "whrctl_fixture_not_real", expiresAt: Date.now() + 600_000})), cipher.final()]);
      await context.addCookies([{name: "hookstride_web_session", value: Buffer.concat([iv, cipher.getAuthTag(), encrypted]).toString("base64url"), url: baseURL!, httpOnly: true}]);
      return route.fulfill({ json: { success: true } });
    }
    if (url.pathname.startsWith("/api/auth")) return route.abort();
    return route.continue();
  });

  await page.setViewportSize({ width: 1366, height: 768 });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/mfa?next=" + encodeURIComponent(destination));
  const content = page.locator(".mfa-page");
  await expect(content).toHaveCSS("background-color", "rgb(9, 9, 11)");
  await expect(content.getByRole("heading", { name: "Two-step verification" })).toBeVisible();
  await expect(content.getByText("Step-up verification", { exact: true })).toBeVisible();
  await expect(content.getByRole("button", { name: "Skip for now" })).toHaveCount(0);
  const code = content.getByLabel("Verification or recovery code");
  await expect(code).toHaveAttribute("inputmode", "text");
  await expect(code).toHaveCSS("border-radius", "12px");

  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ colorScheme: "light" });
  await expect(content).toHaveCSS("background-color", "rgb(247, 246, 244)");
  await expect(code).toHaveCSS("color", "rgb(23, 37, 50)");
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await code.fill("1234abcdef567890");
  await content.getByRole("button", { name: "Verify and continue" }).click();
  await expect.poll(() => new URL(page.url()).pathname.replace(/\/$/, "")).toBe("/app/invitations/accept");
  await expect.poll(() => new URL(page.url()).searchParams.get("token")).toBe("fixture_invite_only_1234");
  expect(posts).toEqual([{ code: "1234abcdef567890" }]);
});
