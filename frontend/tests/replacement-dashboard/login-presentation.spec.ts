import { expect, test } from "@playwright/test";
import {
  GOOGLE_DEV_ORIGIN, GOOGLE_PRODUCTION_ORIGIN, googleBackendMatchesSite,
  googleSignInEnabled,
} from "../../src/lib/google-signin-policy";
import { googleRedirectUri, googleRequestMatchesCallback } from "../../src/lib/google-redirect";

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
  await expect(page.getByRole("link", { name: /Google|SAML SSO/ })).toHaveCount(0);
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

test("Google callback and API authority remain environment-specific", () => {
  const local = "http://127.0.0.1:3213/api/auth/google/start";
  for (const [siteOrigin, backendOrigin] of [
    [GOOGLE_DEV_ORIGIN, "https://api-dev.hookstride.com"],
    [GOOGLE_PRODUCTION_ORIGIN, "https://api.hookstride.com"],
  ]) {
    const start = siteOrigin + "/api/auth/google/start";
    expect(googleSignInEnabled(siteOrigin)).toBe(true);
    expect(googleBackendMatchesSite(siteOrigin, backendOrigin)).toBe(true);
    expect(googleBackendMatchesSite(siteOrigin, undefined)).toBe(false);
    expect(googleBackendMatchesSite(siteOrigin, "https://invalid.example.test")).toBe(false);
    expect(googleRedirectUri({ siteOrigin, requestUrl: start }))
      .toBe(siteOrigin + "/api/auth/google/callback");
    const otherOrigin = siteOrigin === GOOGLE_DEV_ORIGIN ? GOOGLE_PRODUCTION_ORIGIN : GOOGLE_DEV_ORIGIN;
    expect(() => googleRedirectUri({
      siteOrigin, requestUrl: start, explicitUri: otherOrigin + "/api/auth/google/callback",
    })).toThrow();
    for (const uri of [
      siteOrigin + "/api/auth/google/callback?unexpected=1",
      siteOrigin + "/api/auth/google/callback#fragment",
      siteOrigin + "/different-callback",
      "https://untrusted.invalid/api/auth/google/callback",
    ]) {
      expect(() => googleRedirectUri({ siteOrigin, requestUrl: start, explicitUri: uri })).toThrow();
    }
  }
  expect(googleBackendMatchesSite(GOOGLE_DEV_ORIGIN, "https://api.hookstride.com")).toBe(false);
  expect(googleBackendMatchesSite(GOOGLE_PRODUCTION_ORIGIN, "https://api-dev.hookstride.com")).toBe(false);
  expect(googleSignInEnabled("https://untrusted.invalid")).toBe(false);
  expect(googleSignInEnabled(undefined)).toBe(true);
  expect(googleRedirectUri({ requestUrl: local })).toBe("http://127.0.0.1:3213/api/auth/google/callback");
  expect(() => googleRedirectUri({ requestUrl: "https://untrusted.invalid/api/auth/google/start" })).toThrow();
  expect(() => googleRedirectUri({
    siteOrigin: "http://127.0.0.1:3213",
    requestUrl: "https://untrusted.invalid/api/auth/google/start",
  })).toThrow();
  expect(googleRedirectUri({
    requestUrl: "http://localhost:3213/api/auth/google/start", requestHost: "127.0.0.1:3213",
  })).toBe("http://127.0.0.1:3213/api/auth/google/callback");
  expect(() => googleRedirectUri({
    requestUrl: local, requestHost: "untrusted.invalid",
  })).toThrow();
  const localCallback = new URL("http://127.0.0.1:3213/api/auth/google/callback");
  expect(googleRequestMatchesCallback({
    url: "http://localhost:3213/api/auth/google/callback", headers: new Headers({ host: "127.0.0.1:3213" }),
  }, localCallback)).toBe(true);
  expect(googleRequestMatchesCallback({
    url: localCallback.href, headers: new Headers({ host: "localhost:3213" }),
  }, localCallback)).toBe(false);
  expect(googleRequestMatchesCallback({
    url: GOOGLE_DEV_ORIGIN + "/api/auth/google/callback", headers: new Headers({ host: "hookstride.com" }),
  }, new URL(GOOGLE_DEV_ORIGIN + "/api/auth/google/callback"))).toBe(false);
});

test("actual OAuth start emits PKCE, nonce and host-scoped state without contacting Google", async ({ request }) => {
  const response = await request.get("/api/auth/google/start?intent=signup", { maxRedirects: 0 });
  expect(response.status()).toBe(307);
  expect(response.headers()["cache-control"]).toContain("no-store");
  const url = new URL(response.headers().location);
  expect(url.origin + url.pathname).toBe("https://accounts.google.com/o/oauth2/v2/auth");
  const callback = new URL(url.searchParams.get("redirect_uri")!);
  expect(["127.0.0.1", "localhost"]).toContain(callback.hostname);
  expect(callback.pathname).toBe("/api/auth/google/callback");
  expect(url.searchParams.get("response_type")).toBe("code");
  expect(url.searchParams.get("code_challenge_method")).toBe("S256");
  expect(url.searchParams.get("state")).toMatch(/^[A-Za-z0-9_-]{43}$/);
  expect(url.searchParams.get("nonce")).toMatch(/^[A-Za-z0-9_-]{43}$/);
  expect(url.searchParams.get("code_challenge")).toMatch(/^[A-Za-z0-9_-]{43}$/);
  expect(url.searchParams.has("client_secret")).toBe(false);
  const cookie = response.headers()["set-cookie"];
  expect(cookie).toContain("hookstride_google_oauth=");
  expect(cookie).toMatch(/HttpOnly/i);
  expect(cookie).toMatch(/SameSite=lax/i);
  expect(cookie).toContain("Path=/api/auth/google");
  expect(cookie).not.toMatch(/Domain=/i);
  // A mismatched state must fail before the external token exchange.
  const failure = await request.get("/api/auth/google/callback?state=incorrect&code=fixture", {
    headers: { Cookie: cookie.split(";")[0] },
    maxRedirects: 0,
  });
  expect(failure.status()).toBe(307);
  const rejected = new URL(failure.headers().location);
  expect(rejected.pathname).toBe("/login");
  expect(rejected.searchParams.get("signup")).toBe("1");
  expect(rejected.searchParams.get("google_error")).toContain("Invalid Google sign-in state");
  const cleared = failure.headers()["set-cookie"];
  expect(cleared).toContain("hookstride_google_oauth=");
  expect(cleared).toContain("Max-Age=0");
  expect(cleared).not.toContain("hookstride_web_session=");
});

for (const theme of ["light", "dark"] as const) {
  for (const width of [320, 390, 1366]) {
    test(`federated Google then SSO above email on both forms at ${width}px, ${theme}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 820 });
      await page.emulateMedia({ colorScheme: theme });
      for (const signup of [false, true]) {
        await page.goto(signup ? "/login?signup=1" : "/login");
        const google = page.getByRole("link", { name: signup ? "Provision with Google" : "Continue with Google" });
        const sso = page.getByRole("link", { name: "Continue with SAML SSO" });
        const email = page.getByLabel("Email address");
        await expect(google).toHaveAttribute("href", signup ? "/api/auth/google/start?intent=signup" : "/api/auth/google/start");
        await expect(sso).toHaveAttribute("href", "/login/saml");
        const boxes = await Promise.all([google.boundingBox(), sso.boundingBox(), email.boundingBox()]);
        expect(boxes.every(Boolean)).toBe(true);
        const [g, s, m] = boxes;
        expect(g!.y + g!.height).toBeLessThanOrEqual(s!.y);
        expect(s!.y + s!.height).toBeLessThan(m!.y);
        expect(g!.height).toBeGreaterThanOrEqual(40);
        expect(s!.height).toBeGreaterThanOrEqual(40);
        await google.focus();
        await page.keyboard.press("Tab");
        await expect(sso).toBeFocused();
        await page.keyboard.press("Tab");
        await expect(email).toBeFocused();
        await expect(page.locator("[data-hs-theme-toggle], .theme-toggle")).toHaveCount(0);
        expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(2);
        await page.locator(".hs-auth-panel").screenshot({
          path: `test-results/public-source-design/${signup ? "signup" : "login"}-${width}-${theme}.png`,
          animations: "disabled",
        });
      }
    });
  }
}
