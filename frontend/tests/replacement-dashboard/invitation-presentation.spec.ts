import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { expect, test } from "@playwright/test";

const dummy = "fixture_invitation_1234567890";
const invitePath = "/app/invitations/accept/?token=" + dummy;

test("source invitation frame preserves invalid-link handling and the exact sign-in return", async ({ page }) => {
  await page.goto("/app/invitations/accept/?token=bad");
  await expect(page.getByRole("heading", { name: "This link isn’t valid" })).toBeVisible();
  await expect(page.locator(".hs-invite-brand")).toHaveText("Hookstride.");
  await expect(page.getByRole("link", { name: "Sign in to Hookstride" })).toHaveAttribute("href", "/login");
  await expect(page.getByRole("button", { name: "Accept invitation" })).toHaveCount(0);

  await page.goto(invitePath);
  const url = new URL(page.url());
  expect(url.pathname).toBe("/login");
  expect(url.searchParams.get("next")).toBe(invitePath);
});

test("invitation frame requires an explicit scoped accept and distinguishes the wrong account", async ({ context, page, baseURL }) => {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET ?? "replacement-dashboard-test-only-session-secret-123456789";
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(secret).digest(), iv);
  const payload = JSON.stringify({ version: 1, token: "whrctl_fixture_not_real", expiresAt: Date.now() + 600_000 });
  const encrypted = Buffer.concat([cipher.update(payload), cipher.final()]);
  const session = Buffer.concat([iv, cipher.getAuthTag(), encrypted]).toString("base64url");
  await context.addCookies([{ name: "hookstride_web_session", value: session, url: baseURL!, httpOnly: true }]);

  const writes: unknown[] = [];
  await page.route("**/api/control/workspaces/invitations/accept", (route) => {
    writes.push({ method: route.request().method(), body: route.request().postDataJSON() });
    return route.fulfill({ status: 400, json: ["This invitation was sent to a different email."] });
  });
  await page.goto(invitePath);
  await expect(page.getByRole("heading", { name: "Join your workspace" })).toBeVisible();
  await expect(page.locator(".hs-invite-brand")).toHaveText("Hookstride.");
  expect(writes).toEqual([]);
  await page.getByRole("button", { name: "Accept invitation" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("You’re signed in with a different email.");
  await expect(page.getByRole("button", { name: "Sign out and use the invited email" })).toBeVisible();
  expect(writes).toEqual([{ method: "POST", body: { token: dummy } }]);
});
