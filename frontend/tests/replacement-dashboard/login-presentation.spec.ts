import { expect, test } from "@playwright/test";

test("the pushed sign-in presentation retains personal email sign-in and enterprise discovery", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 770 });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/login");
  await expect(page.getByRole("button", { name: /theme|dark mode|light mode/i })).toHaveCount(0);
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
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

for (const [width, height, theme] of [[1361, 647, "light"], [1361, 647, "dark"], [375, 812, "light"]] as const) {
  test(`signup follows the OS at ${width}×${height} in ${theme} mode`, async ({ page }) => {
    await page.addInitScript(value => localStorage.setItem("webhook-docs-theme", value), theme === "dark" ? "light" : "dark");
    await page.emulateMedia({ colorScheme: theme });
    await page.setViewportSize({ width, height });
    await page.goto("/login?signup=1");
    const shell = page.locator('[data-auth-view="signup"]');
    const grid = shell.locator(".hs-auth-grid");
    const panel = shell.locator(".hs-auth-panel");
    await expect(shell).toHaveCSS("background-color", theme === "dark" ? "rgb(9, 9, 11)" : "rgb(247, 246, 244)");
    await expect(shell).toHaveCSS("background-image", /radial-gradient/);
    await expect(panel).toHaveCSS("background-color", theme === "dark" ? "rgb(17, 17, 20)" : "rgb(255, 255, 255)");
    for (const label of ["Email address", "Organization name"]) {
      const field = page.getByLabel(label);
      await expect(field).toHaveCSS("background-color", "rgb(255, 255, 255)");
      await expect(field).toHaveCSS("color", "rgb(23, 37, 50)");
      await expect(field).toHaveCSS("height", "44px");
    }
    await expect(page.getByRole("button", { name: "Send sign-in code" })).toHaveCSS("background-color", "rgb(185, 91, 68)");
    const title = grid.getByRole("heading", { level: 1 });
    const [headlineBox, panelBox] = await Promise.all([title.boundingBox(), panel.boundingBox()]);
    expect(headlineBox).not.toBeNull();
    expect(panelBox).not.toBeNull();
    if (width === 1361) {
      expect(panelBox!.width).toBeCloseTo(440, 0);
      expect(panelBox!.x).toBeCloseTo(796.5, 0);
      expect(headlineBox!.x).toBeCloseTo(124.5, 0);
      expect(headlineBox!.x + headlineBox!.width).toBeLessThan(panelBox!.x);
    } else {
      expect(panelBox!.y).toBeGreaterThan(headlineBox!.y + headlineBox!.height);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(3);
  });
}
