import { expect, test } from "@playwright/test";

test("the pushed sign-in presentation retains personal email sign-in and enterprise discovery", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 770 });
  await page.goto("/login");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(/Route every event\.\s*Own every retry\./);
  await expect(page.getByRole("heading", { name: "Enter your workspace" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Continue with SAML SSO" })).toHaveAttribute("href", "/login/saml");
  await expect(page.locator('a[href^="/api/auth/saml/start"]')).toHaveCount(0);
  await expect(page.locator(".hs-auth-panel")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(3);
  await expect(page.getByRole("link", { name: "Create one" })).toHaveAttribute("href", "/login?signup=1");
});

test("the redesigned signup sends only workspace and email, then verifies the submitted challenge", async ({ page }) => {
  const challenge = "11111111-1111-4111-8111-111111111111";
  const starts: unknown[] = [];
  const verifies: unknown[] = [];
  await page.route("**/api/auth/start", route => {
    starts.push(route.request().postDataJSON());
    return route.fulfill({ json: { challenge } });
  });
  await page.route("**/api/auth/verify", route => {
    verifies.push(route.request().postDataJSON());
    return route.fulfill({ status: 400, json: { detail: "Fixture code expired." } });
  });
  await page.goto("/login?signup=1");
  await expect(page.getByRole("heading", { name: "Launch a Hookstride org" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Terms of Service" })).toHaveAttribute("href", "/terms");
  await page.getByLabel("Email address").fill("personal@example.test");
  await page.getByLabel("Organization name").fill(" Personal Workspace ");
  await page.getByRole("button", { name: "Send sign-in code" }).click();
  await expect(page.getByRole("heading", { name: "Confirm your 8-char code" })).toBeVisible();
  expect(starts).toEqual([{ email: "personal@example.test", workspace_name: "Personal Workspace" }]);
  for (const [i, digit] of [..."12345678"].entries()) await page.getByLabel(`Digit ${i + 1} of 8`).fill(digit);
  await expect(page.getByText("Fixture code expired.", { exact: true })).toBeVisible();
  expect(verifies).toEqual([{ challenge, code: "12345678" }]);
  await page.getByRole("button", { name: "Change email address" }).click();
  await expect(page.getByRole("heading", { name: "Launch a Hookstride org" })).toBeVisible();
});
