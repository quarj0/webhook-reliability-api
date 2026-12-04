import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { expect, test } from "@playwright/test";

const token = "synthetic-invitation-fixture-not-a-real-token";
// Next canonicalizes a trailing slash on the frontend; Django requires one.
const acceptPath = "/app/invitations/accept";
const path = acceptPath + "?token=" + token;
const onboarding = "https://example.test" + acceptPath + "/?token=" + token;

test("signed-out invite opens first-party onboarding", async ({ request, page }) => {
  const response = await request.get(path, { maxRedirects: 0 });
  expect(response.status()).toBe(307);
  expect(response.headers().location).toBe(onboarding);
  const malformedPath = acceptPath + "?token=%2F%2Fevil.test";
  const malformed = await request.get(
    malformedPath,
    { maxRedirects: 0 },
  );
  expect(malformed.status()).toBe(200);
  expect(malformed.headers().location).toBeUndefined();
  await page.goto(malformedPath);
  await expect(page.getByRole("button", { name:"Accept invitation", exact:true })).toHaveCount(0);
});

test("wrong invite email is not expired and offers account switching", async ({
  page,
  context,
}) => {
  // Matches the synthetic Playwright server only, never a real session.
  const key = createHash("sha256")
    .update("staging-browser-tests-only-secret-at-least-32-chars")
    .digest();
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", key, iv);
  const sealed = Buffer.concat([
    cipher.update(
      JSON.stringify({
        version: 1,
        token: "whrctl_synthetic_test",
        expiresAt: Date.now() + 60_000,
      }),
    ),
    cipher.final(),
  ]);
  await context.addCookies([
    {
      name: "hookstride_web_session",
      value: Buffer.concat([iv, cipher.getAuthTag(), sealed]).toString(
        "base64url",
      ),
      url: "http://127.0.0.1:3211",
      httpOnly: true,
    },
  ]);
  let logout = 0;
  await page.route(
    "**/api/control/workspaces/invitations/accept",
    async (route) => {
      expect(route.request().postDataJSON()).toEqual({ token });
      await route.fulfill({
        status: 400,
        json: ["This invitation was sent to a different email."],
      });
    },
  );
  await page.route("**/api/auth/logout", async (route) => {
    logout++;
    expect(route.request().method()).toBe("POST");
    await route.fulfill({ json: { success: true } });
  });
  await page.route(onboarding, (route) =>
    route.fulfill({ body: "Synthetic onboarding" }),
  );
  await page.goto(path);
  await page.getByRole("button", { name: "Accept invitation" }).click();
  const feedback = page.getByRole("alert").and(page.locator(".hs-invite-feedback"));
  await expect(feedback).toContainText("different email");
  await expect(feedback).not.toContainText("expired");
  expect(logout).toBe(0);
  await page
    .getByRole("button", { name: "Sign out and use the invited email" })
    .click();
  await expect(page).toHaveURL(onboarding);
  expect(logout).toBe(1);
});
