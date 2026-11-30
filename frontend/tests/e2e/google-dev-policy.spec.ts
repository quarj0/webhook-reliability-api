import { expect, test } from "@playwright/test";
import { googleSignInEnabled } from "../../src/lib/google-signin-policy";

test(
  "development Worker never offers the production Google OAuth flow",
  { tag: "@device-independent" },
  () => {
    expect(
      googleSignInEnabled("https://hookstride-dev.quarjoba.workers.dev"),
    ).toBe(false);
    expect(googleSignInEnabled("https://staging.example.test")).toBe(false);
    expect(googleSignInEnabled("https://hookstride.com")).toBe(true);
    // Keep existing local Next.js OAuth UI tests possible when no site
    // origin is explicitly configured; the OAuth route still checks secrets.
    expect(googleSignInEnabled(undefined)).toBe(true);
  },
);

test("development UI hides the Google entry points", async ({ page }) => {
  test.skip(
    process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN !==
      "https://hookstride-dev.quarjoba.workers.dev",
    "Run this browser assertion with the development site-origin binding.",
  );
  for (const path of ["/login", "/login?signup=1"]) {
    await page.goto(path);
    await expect(
      page.getByRole("textbox", { name: "Email address" }),
    ).toBeVisible();
    await expect(page.getByRole("link", { name: /with Google/i })).toHaveCount(
      0,
    );
    await expect(page.locator(".auth-divider")).toHaveCount(0);
  }
});
