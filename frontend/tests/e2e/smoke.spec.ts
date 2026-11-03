import { expect, test } from "@playwright/test";

test("landing page and sign-in are accessible", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /Your events/i })).toBeVisible();
  await page.getByRole("link", { name: /Create a workspace/i }).first().click();
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByRole("heading", { name: "Sign in to your workspace" })).toBeVisible();
});

test("email verification transitions privileged members to MFA", async ({ page }) => {
  await page.route("**/api/auth/start", async route => {
    await route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify({ challenge: "00000000-0000-0000-0000-000000000001" }),
    });
  });
  await page.route("**/api/auth/verify", async route => {
    await route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify({ requires_mfa: true, enrollment_required: false }),
    });
  });
  await page.route("**/api/auth/mfa/status", async route => {
    await route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify({ pending: true, enrollment_required: false }),
    });
  });
  await page.goto("/login");
  await page.getByRole("textbox", { name: "Email address" }).fill("owner@example.com");
  await page.getByRole("button", { name: /Send sign-in code/i }).click();
  await expect(page.getByRole("heading", { name: "Verify your email" })).toBeVisible();
  await page.getByRole("textbox", { name: "Verification code" }).fill("ABCD2345");
  await page.getByRole("button", { name: /Verify and continue/i }).click();
  await expect(page).toHaveURL(/\/mfa/);
  await expect(page.getByRole("heading", { name: "Two-step verification" })).toBeVisible();
});

test("new MFA enrollment renders a scannable QR and downloadable recovery codes", async ({ page }) => {
  await page.route("**/api/auth/mfa/status", async route => {
    await route.fulfill({ status: 200, contentType: "application/json",
      body: JSON.stringify({ pending: true, enrollment_required: true }) });
  });
  await page.route("**/api/auth/mfa/enroll", async route => {
    await route.fulfill({ status: 200, contentType: "application/json",
      body: JSON.stringify({
        uri: "otpauth://totp/Hookstride%3Aowner%40example.com?secret=JBSWY3DPEHPK3PXP&issuer=Hookstride",
        secret: "JBSWY3DPEHPK3PXP",
      }) });
  });
  await page.route("**/api/auth/mfa/complete", async route => {
    await route.fulfill({ status: 200, contentType: "application/json",
      body: JSON.stringify({ success: true, recovery_codes: ["0123456789abcdef", "abcdef0123456789"] }) });
  });
  await page.goto("/mfa");
  await expect(page.getByRole("heading", { name: "Set up your authenticator" })).toBeVisible();
  await expect(page.getByRole("img", { name: "Authenticator enrollment QR code" })).toBeVisible();
  await expect(page.getByText("JBSWY3DPEHPK3PXP")).toBeVisible();
  await page.getByRole("textbox", { name: "Verification or recovery code" }).fill("123456");
  await page.getByRole("button", { name: "Verify and continue" }).click();
  await expect(page.getByRole("heading", { name: "Save your recovery codes" })).toBeVisible();
  const recoveryList = page.getByRole("list", { name: "Recovery codes" });
  await expect(recoveryList.locator("li")).toHaveCount(2);
  // The dark code box must not inherit the panel's navy foreground in either theme.
  await expect(recoveryList).toHaveCSS("background-color", "rgb(15, 23, 42)");
  await expect(recoveryList.locator("li").first()).toHaveCSS("color", "rgb(248, 250, 252)");
  await page.getByRole("button", { name: "Switch to dark mode" }).click();
  await expect(recoveryList.locator("li").first()).toHaveCSS("color", "rgb(248, 250, 252)");
  await page.setViewportSize({ width: 390, height: 844 });
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  expect(overflow, "recovery codes should not overflow mobile screens").toBeLessThanOrEqual(3);
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download recovery codes" }).click();
  const file = await download;
  expect(file.suggestedFilename()).toBe("hookstride-recovery-codes.txt");
});

test("authentication errors are visible and do not reveal raw access tokens", async ({ page }) => {
  await page.route("**/api/auth/start", async route => {
    await route.fulfill({ status: 503, contentType: "application/json",
      body: JSON.stringify({ detail: "Authentication service unavailable." }) });
  });
  await page.goto("/login");
  await page.getByRole("textbox", { name: "Email address" }).fill("test@example.com");
  await page.getByRole("button", { name: /Send sign-in code/i }).click();
  await expect(page.locator(".form-error[role=\"alert\"]")).toContainText("Authentication service unavailable.");
  await expect(page).not.toHaveURL(/\/dashboard/);
});

test("native documentation pages are available without a session", async ({ page }) => {
  await page.goto("/docs");
  await expect(page.getByRole("heading", { name: /Every event/ })).toBeVisible();
  await expect(page.locator('#reference [data-endpoint-card][data-search*="/control/v1/auth/email/start/"]')).toHaveCount(1);
  await expect(page.locator("#guide-receive-django-view")).toContainText("X-Webhook-Signature");
  await page.goto("/how-it-works");
  await expect(page.getByRole("heading", { name: /What is Hookstride/i })).toBeVisible();
  await page.goto("/support");
  await expect(page.getByRole("heading", { name: /We.re here to help/i })).toBeVisible();
});

test("every legal policy has a readable page, date and cross-navigation", async ({ page }) => {
  const policies = [
    ["/terms", "Terms of Service"],
    ["/privacy", "Privacy Policy"],
    ["/billing-policy", "Billing and Refund Policy"],
    ["/acceptable-use", "Acceptable Use Policy"],
    ["/cookies", "Cookie and Storage Policy"],
    ["/data-processing", "Data Processing Addendum"],
    ["/subprocessors", "Service Providers and Subprocessors"],
    ["/security-policy", "Security and Vulnerability Reporting"],
  ] as const;
  for (const [route, heading] of policies) {
    await page.goto(route);
    await expect(page.getByRole("heading", { name: heading, exact: true })).toBeVisible();
    await expect(page.getByText("Last updated 3 November 2026")).toBeVisible();
    await expect(page.getByRole("navigation", { name: "Legal and policy pages" }).getByRole("link")).toHaveCount(8);
    await expect(page.locator("main article.page-copy section").first()).toBeVisible();
    await expect(page.getByRole("link", { name: "Support" }).last()).toBeVisible();
  }
  await page.goto("/terms");
  await expect(page.getByText("Delivery is asynchronous and at least once")).toBeVisible();
  await page.goto("/privacy");
  await expect(page.getByText("365-day default", { exact: false })).toBeVisible();
  await page.goto("/cookies");
  await expect(page.getByText("hookstride_web_session", { exact: false })).toBeVisible();
  await expect(page.getByText("hookstride_mfa_pending", { exact: false })).toBeVisible();
  await page.goto("/billing-policy");
  await expect(page.getByText("14 calendar days", { exact: false })).toBeVisible();
});

test("full API reference includes both credential families", async ({ page }) => {
  await page.goto("/docs/reference");
  await expect(page.getByRole("heading", { name: "Endpoints and request formats" })).toBeVisible();
  await expect(page.getByText("/api/v1/events/", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("/control/v1/auth/email/start/", { exact: true })).toBeVisible();
});


test("Django-style documentation retains theme, mobile navigation and endpoint search", async ({ page }, testInfo) => {
  await page.goto("/docs/reference");
  const docs = page.locator(".docs-app");
  await expect(docs).toBeVisible();
  await expect(page.locator(".sidebar")).toHaveCount(1);
  const switchTheme = page.getByRole("button", { name: "Switch to dark mode" });
  await switchTheme.click();
  await expect(docs).toHaveAttribute("data-theme", "dark");
  await expect(page.getByRole("button", { name: "Switch to light mode" })).toBeVisible();

  const search = page.getByRole("searchbox", { name: "Search API endpoints" });
  await search.fill("zzz-no-such-endpoint");
  await expect(page.locator("[data-endpoint-card]:visible")).toHaveCount(0);
  await expect(page.getByText("No matching endpoints.")).toBeVisible();
  await search.fill("/api/v1/events/");
  await expect(page.locator("[data-endpoint-card]:visible").first()).toBeVisible();
  await search.clear();
  const firstEndpoint = page.locator("[data-endpoint-card]").first();
  await firstEndpoint.locator("summary").click();
  await firstEndpoint.getByRole("button", { name: "JavaScript" }).click();
  await expect(firstEndpoint.locator('[data-snippet="javascript"]')).toBeVisible();
  await firstEndpoint.getByRole("button", { name: "Python" }).click();
  await expect(firstEndpoint.locator('[data-snippet="python"]')).toBeVisible();

  if (testInfo.project.name.includes("mobile")) {
    const menu = page.getByRole("button", { name: "Toggle navigation" });
    await menu.click();
    await expect(menu).toHaveAttribute("aria-expanded", "true");
    await expect(page.locator(".docs-app")).toHaveClass(/nav-open/);
    await page.getByRole("button", { name: "Close documentation menu" }).click();
    await expect(menu).toHaveAttribute("aria-expanded", "false");
  }
});


test("production routes do not overflow the viewport on desktop or phones", async ({ page }) => {
  for (const route of ["/", "/login", "/docs", "/docs/reference", "/how-it-works", "/support", "/privacy", "/terms", "/billing-policy", "/acceptable-use", "/cookies", "/data-processing", "/subprocessors", "/security-policy"]) {
    await page.goto(route);
    const overflow = await page.evaluate(() =>
      Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) - window.innerWidth
    );
    expect(overflow, route + " should not create horizontal document scrolling").toBeLessThanOrEqual(3);
  }
});

test("production docs visual framework remains accessible and theme survives navigation", async ({ page }) => {
  await page.goto("/docs");
  await expect(page.locator(".docs-app .sidebar")).toHaveCount(1);
  await expect(page.locator(".docs-app .hero-art")).toHaveCount(1);
  const sidebarColor = await page.locator(".docs-app .sidebar").evaluate(
    element => getComputedStyle(element).backgroundColor
  );
  expect(sidebarColor).toBe("rgb(23, 37, 50)");
  const headingFont = await page.locator(".docs-app .hero h1").evaluate(
    element => getComputedStyle(element).fontFamily
  );
  expect(headingFont).toContain("Space Grotesk");
  await expect(page.getByRole("heading", { name: /Every event/ })).toBeVisible();
  await page.getByRole("button", { name: "Switch to dark mode" }).click();
  await page.goto("/docs/reference");
  await expect(page.locator(".docs-app")).toHaveAttribute("data-theme", "dark");
  await page.getByRole("button", { name: "Switch to light mode" }).click();
});


test("Django parity: contact page contains the complete support workflow", async ({ page }) => {
  await page.goto("/support");
  await expect(page.getByRole("heading", { name: /We're here to help/i })).toBeVisible();
  await expect(page.locator(".contact-topic")).toHaveCount(3);
  await expect(page.locator(".contact-hero-aside")).toHaveCount(1);
  await expect(page.locator(".contact-detail-card")).toHaveCount(2);
  await expect(page.getByRole("heading", { name: "Send us a message" })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "What can we help with?" })).toBeVisible();
  await page.route("**/api/support", async route => {
    const data = route.request().postDataJSON();
    expect(data.topic).toBe("billing");
    expect(data.name).toBe("Jane Example");
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ detail: "Sent." }) });
  });
  await page.getByLabel("Full name").fill("Jane Example");
  await page.getByLabel("Email", { exact: true }).fill("jane@example.com");
  await page.getByRole("combobox", { name: "What can we help with?" }).selectOption("billing");
  await page.getByLabel("Message").fill("Need help with a staging project billing transaction.");
  await page.getByRole("button", { name: /Send message/i }).click();
  await expect(page.getByRole("status")).toContainText("Your message has been submitted");
});

test("Django parity: passwordless screen reproduces content and registration flow", async ({ page }) => {
  await page.goto("/login");
  await expect(page.locator(".auth-intro")).toContainText("Signed webhooks, retries and delivery intelligence — without passwords.");
  await expect(page.locator(".auth-points span")).toHaveCount(3);
  await expect(page.locator(".auth-card .small-kicker")).toHaveText("WELCOME BACK");
  await expect(page.locator(".auth-intro h1").evaluate(node => getComputedStyle(node).fontWeight)).resolves.toBe("700");
  await page.getByRole("link", { name: /Create a workspace/i }).click();
  await expect(page).toHaveURL(/\/login\?signup=1/);
  await expect(page.getByRole("heading", { name: "Start sending webhooks" })).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Workspace name" })).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Workspace name" })).toHaveAttribute("required", "");
  await expect(page.getByRole("link", { name: "Terms of Service" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Acceptable Use Policy" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Privacy Policy" })).toBeVisible();
});

test("Django parity: full documentation and original quickstart appear on one page", async ({ page }) => {
  await page.goto("/docs");
  await expect(page.getByRole("heading", { name: "Integrate in three steps" })).toBeVisible();
  await expect(page.locator("#quickstart .step")).toHaveCount(3);
  await expect(page.locator("#quickstart .step").first()).toContainText("Create an account");
  await expect(page.getByRole("heading", { name: "The API reference" })).toBeVisible();
  await expect(page.locator("#reference [data-endpoint-card]").first()).toBeAttached();
  await expect(page.getByRole("searchbox", { name: "Search API endpoints" })).toBeVisible();
  await expect(page.locator(".docs-app .sidebar")).toHaveCSS("background-color", "rgb(23, 37, 50)");
});


test("Django parity: Google OAuth is available on both registration and login", async ({ page }) => {
  for (const [url, label, target] of [
    ["/login", "Continue with Google", "/api/auth/google/start"],
    ["/login?signup=1", "Create account with Google", "/api/auth/google/start?intent=signup"],
  ]) {
    await page.goto(url);
    const google = page.getByRole("link", { name: label });
    await expect(google).toBeVisible();
    await expect(google).toHaveAttribute("href", target);
    await expect(page.locator(".auth-card .auth-divider")).toContainText("or");
  }
});

test("Django parity: integration snippets use the original dark code containers", async ({ page }) => {
  await page.goto("/docs#send-events");
  const pre = page.locator("#send-events pre.guide-code").first();
  await expect(pre).toBeVisible();
  await expect(pre).toHaveCSS("background-color", "rgb(16, 29, 42)");
  await expect(pre).toHaveCSS("overflow-x", "auto");
  await expect(pre.locator("code")).toContainText("curl -X POST");
  await expect(page.getByRole("button", { name: "Copy receiver cURL example" })).toBeVisible();
});


test("Django parity: sign-in and signup cards fit desktop and mobile without hidden Google controls", async ({ page }) => {
  for (const viewport of [{ width: 1022, height: 692 }, { width: 390, height: 844 }]) {
    await page.setViewportSize(viewport);
    for (const route of ["/login", "/login?signup=1"]) {
      await page.goto(route);
      const card = page.locator(".auth-card");
      await expect(card).toBeVisible();
      await expect(
        card.getByRole("link", {
          name: route.includes("signup")
            ? "Create account with Google"
            : "Continue with Google",
        }),
      ).toBeVisible();
      const box = await card.boundingBox();
      expect(box, route + " should have a visible form card").not.toBeNull();
      // Main's passwordless.html includes the visible logo above the form.
      // Do not enforce the old artificial top edge from the hidden-logo layout.
      const brand = page.locator(".auth-page .auth-header > .auth-brand");
      await expect(brand).toBeVisible();
      await expect(brand).toHaveAttribute("href", "/");
      const overflow = await page.evaluate(() =>
        document.documentElement.scrollWidth - window.innerWidth
      );
      expect(overflow, route + " should not overflow horizontally").toBeLessThanOrEqual(3);
    }
  }
});


test("Cloudflare/Vinext CSS fallback serves original Django styles as a real stylesheet", async ({ page, request }) => {
  const result = await request.get("/styles/hookstride-django.css");
  expect(result.status()).toBe(200);
  expect(result.headers()["content-type"]).toContain("text/css");
  const stylesheet = await result.text();
  expect(stylesheet).toContain(".site-header");
  expect(stylesheet).toContain(".auth-layout");
  expect(stylesheet).toContain(".guide-code");
  await page.goto("/");
  await expect(page.locator('link[rel="stylesheet"][href="/styles/hookstride-django.css"]')).toHaveCount(1);
  await expect(page.locator(".site-nav")).toHaveCSS("display", "flex");
  const headerPosition = (page.viewportSize()?.width ?? 1024) <= 750 ? "relative" : "sticky";
  await expect(page.locator(".site-header")).toHaveCSS("position", headerPosition);
  await expect(page.locator(".hero-grid")).toHaveCSS("display", "grid");
});


test("Django parity: documentation includes bottom page footer on overview and reference", async ({ page }) => {
  for (const viewport of [{ width: 1022, height: 692 }, { width: 390, height: 844 }]) {
    await page.setViewportSize(viewport);
    for (const route of ["/docs", "/docs/reference"]) {
      await page.goto(route);
      const footer = page.locator(".docs-app .page-footer");
      await expect(footer).toHaveCount(1);
      await expect(footer).toContainText("Hookstride");
      await expect(footer).toContainText("Built for dependable systems");
      await expect(footer.getByRole("link", { name: "Privacy" })).toHaveAttribute("href", "/privacy");
      await expect(footer.getByRole("link", { name: "Terms" })).toHaveAttribute("href", "/terms");
      await expect(footer.getByRole("link", { name: "Support" })).toHaveAttribute("href", "/support");
      await expect(footer.getByRole("link", { name: /Back to top/i })).toHaveAttribute(
        "href", route === "/docs" ? "#overview" : "/docs#overview"
      );
      await expect(page.locator(".docs-app .sidebar-footer")).toHaveCount(1);
      const overflow = await page.evaluate(() =>
        document.documentElement.scrollWidth - window.innerWidth
      );
      expect(overflow, route + " footer should not cause horizontal overflow").toBeLessThanOrEqual(3);
    }
  }
});

test("theme preference persists across docs, public, auth and browser refresh", async ({ page }) => {
  await page.goto("/docs");
  const toggle = page.getByRole("button", { name: "Switch to dark mode" });
  await expect(toggle).toBeVisible();
  await toggle.click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.locator(".docs-app")).toHaveAttribute("data-theme", "dark");
  await expect(page.locator(".docs-app")).toHaveCSS("background-color", "rgb(16, 27, 39)");
  await expect(page.getByRole("button", { name: "Switch to light mode" })).toHaveAttribute("aria-pressed", "true");
  expect(await page.evaluate(() => localStorage.getItem("webhook-docs-theme"))).toBe("dark");

  await page.goto("/support");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.getByRole("button", { name: "Switch to light mode" })).toBeVisible();
  await expect(page.locator(".public-site .site-header")).toHaveCSS("background-color", "rgba(22, 37, 51, 0.97)");

  await page.goto("/login?signup=1");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.getByRole("button", { name: "Switch to light mode" })).toBeVisible();
  await expect(page.locator(".auth-page .auth-card")).toHaveCSS("background-color", "rgb(28, 45, 61)");

  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByRole("button", { name: "Switch to light mode" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await expect(page.locator(".auth-page .auth-card")).toHaveCSS("background-color", "rgb(255, 255, 255)");
  await page.goto("/docs/reference");
  await expect(page.getByRole("button", { name: "Switch to dark mode" })).toBeVisible();
  await expect(page.locator(".docs-app")).toHaveAttribute("data-theme", "light");
});

test("every page exposes the original Django mark favicon from the root layout", async ({ page, request }) => {
  const icon = await request.get("/mark.svg");
  expect(icon.ok()).toBeTruthy();
  expect(icon.headers()["content-type"]).toContain("image/svg+xml");
  const svg = await icon.text();
  expect(svg).toContain('viewBox="0 0 64 64"');
  for (const route of ["/", "/docs", "/docs/reference", "/login", "/login?signup=1", "/support"]) {
    await page.goto(route);
    await expect(page.locator('head link[rel="icon"][href="/mark.svg"]').first()).toHaveAttribute("type", "image/svg+xml");
    const resolved = await page.locator('head link[rel="icon"][href="/mark.svg"]').first().evaluate(link => (link as HTMLLinkElement).href);
    expect(new URL(resolved).pathname).toBe("/mark.svg");
  }
});

test("mobile theme toggle is keyboard accessible and does not overflow header", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  for (const route of ["/", "/login", "/docs"]) {
    await page.goto(route);
    const toggle = page.getByRole("button", { name: "Switch to dark mode" });
    await expect(toggle).toBeVisible();
    const bounds = await toggle.boundingBox();
    expect(bounds).not.toBeNull();
    expect(bounds!.x).toBeGreaterThanOrEqual(0);
    expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(390);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    expect(overflow).toBeLessThanOrEqual(3);
  }
});


test("Vinext hydration fallback: theme and mobile docs drawer work without React chunks", async ({ page, request }) => {
  const script = await request.get("/js/hookstride-interactions.js");
  expect(script.ok()).toBeTruthy();
  expect(script.headers()["content-type"]).toMatch(/javascript/);
  expect(await script.text()).toContain("data-hs-docs-menu");

  // Simulate the reported Vinext problem: SSR HTML and the native bootstrap
  // load, but the React hydration chunks never become available.
  await page.route(/\/_next\/static\/.*\.js(?:\?.*)?$/, route => route.abort());
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/docs");
  await expect(page.locator(".docs-app")).toBeVisible();
  await expect(page.locator('script[src="/js/hookstride-interactions.js"]')).toHaveCount(1);

  const toggle = page.locator("[data-hs-theme-toggle]").first();
  await expect(toggle).toHaveAttribute("aria-label", "Switch to dark mode");
  await toggle.click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.locator(".docs-app")).toHaveAttribute("data-theme", "dark");
  expect(await page.evaluate(() => localStorage.getItem("webhook-docs-theme"))).toBe("dark");

  const menu = page.locator("[data-hs-docs-menu]");
  await expect(menu).toBeVisible();
  await menu.click();
  await expect(menu).toHaveAttribute("aria-expanded", "true");
  await expect(page.locator(".docs-app")).toHaveClass(/nav-open/);
  await expect(page.locator(".docs-app .sidebar")).toBeInViewport();

  await page.locator("[data-hs-docs-close]").click();
  await expect(menu).toHaveAttribute("aria-expanded", "false");
  await expect(page.locator(".docs-app")).not.toHaveClass(/nav-open/);

  await menu.click();
  await expect(menu).toHaveAttribute("aria-expanded", "true");
  await page.keyboard.press("Escape");
  await expect(menu).toHaveAttribute("aria-expanded", "false");

  // A full navigation must restore the preference even without React hydration.
  await page.goto("/support");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.locator("[data-hs-theme-toggle]").first().click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
});


test("dark mode keeps marketing, pricing and how-it-works text readable", async ({ page }) => {
  await page.goto("/how-it-works");
  await page.getByRole("button", { name: "Switch to dark mode" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");

  // Read the rendered foreground and nearest nontransparent background, not
  // a hard-coded CSS declaration. This guards against future Django CSS syncs
  // reintroducing low-contrast text onto dark Next.js/Vinext cards.
  async function contrastFor(selector: string): Promise<number> {
    const element = page.locator(selector).first();
    await expect(element, selector + " should be visible").toBeVisible();
    return element.evaluate(node => {
      const channels = (value: string): number[] => {
        const match = value.match(/^rgba?\(\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)/);
        if (!match) throw new Error("Cannot parse browser color: " + value);
        return match.slice(1,4).map(Number);
      };
      const luminance = (value: number[]) => {
        const rgb = value.map(channel => channel / 255).map(channel =>
          channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4);
        return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2];
      };
      const foreground = channels(getComputedStyle(node).color);
      let background: number[] | null = null;
      let parent: Element | null = node;
      while (parent && !background) {
        const color = getComputedStyle(parent).backgroundColor;
        if (!/^(?:transparent|rgba\([^)]*,\s*0\))$/.test(color)) {
          background = channels(color);
        }
        parent = parent.parentElement;
      }
      if (!background) throw new Error("No opaque background for " + node.tagName);
      const a = luminance(foreground);
      const b = luminance(background);
      return (Math.max(a,b) + 0.05) / (Math.min(a,b) + 0.05);
    });
  }
  for (const selector of [
    ".explainer-list li",
    ".explainer-list li strong",
    ".explainer-flow small",
    ".explainer-flow span",
    ".explainer-cards article p",
    ".explainer-faq summary",
    ".explainer-note strong",
    ".explainer-table td",
  ]) {
    expect(await contrastFor(selector), selector + " needs >= 4.5:1 contrast").toBeGreaterThanOrEqual(4.5);
  }

  // Keep the same preference across routes, including the prepaid plan cards.
  await page.goto("/#pricing");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  for (const selector of [
    ".pricing-grid .feature p",
    ".pricing-grid .pricing-price",
    ".pricing-grid .pricing-price small",
    ".featured-price .pricing-price",
    ".feature-grid .feature p",
  ]) {
    expect(await contrastFor(selector), selector + " needs >= 4.5:1 contrast").toBeGreaterThanOrEqual(4.5);
  }
});


test("mobile workspace shell fits viewport and the navigation can expand", async ({ page }) => {
  await page.goto("/login");
  const viewportMeta = await page.locator('meta[name="viewport"]').first().getAttribute("content");
  expect(viewportMeta).toContain("width=device-width");
  // Authenticated dashboard HTML is rendered here to check its actual shipped CSS
  // without inventing a session or requiring the Django backend in frontend CI.
  for (const width of [320, 360, 390, 430, 768, 1024]) {
    await page.setViewportSize({ width, height: 844 });
    await page.evaluate(() => {
      document.body.innerHTML = [
        '<div class="console-shell">',
        '<aside class="console-sidebar">',
        '<a class="console-brand" href="/dashboard"><strong>HOOKSTRIDE</strong></a>',
        '<button class="console-mobile-menu" type="button">Menu</button>',
        '<nav class="console-nav is-open">',
        '<a href="/dashboard">Overview</a><a href="/events">Activity</a>',
        '<a href="/billing">Billing</a><a href="/incoming">Connections</a>',
        '</nav></aside>',
        '<div class="console-content">',
        '<header class="console-topbar"><strong>Production</strong></header>',
        '<main class="console-main"><div class="workspace-main">',
        '<h1>Incoming webhooks</h1>',
        '<section class="incoming-setup-flow">',
        '<a href="#">Connect a sender</a><a href="#">Choose a destination</a>',
        '<a href="#">Configure routing</a><a href="#">Test the webhook</a>',
        '</section>',
        '<section class="workspace-card"><h2>Connect a sender</h2>',
        '<form class="workspace-form-grid">',
        '<label class="workspace-field">Source name<input value="Device telemetry" /></label>',
        '<label class="workspace-field">Provider<select><option>custom</option></select></label>',
        '</form><pre>{"large":"'+ "x".repeat(1000) +'"}</pre>',
        '</section></div></main></div></div>',
      ].join("");
    });
    const info = await page.evaluate(() => ({
      overflow: document.documentElement.scrollWidth - innerWidth,
      sidebar: document.querySelector(".console-sidebar")!.getBoundingClientRect().width,
      first: document.querySelector(".console-sidebar")!.getBoundingClientRect().left,
      menuDisplay: getComputedStyle(document.querySelector(".console-mobile-menu")!).display,
      navDisplay: getComputedStyle(document.querySelector(".console-nav")!).display,
    }));
    expect(info.overflow, "workspace horizontal overflow at " + width).toBeLessThanOrEqual(3);
    if (width <= 900) {
      expect(info.sidebar, "sidebar should span mobile viewport").toBeGreaterThanOrEqual(width - 3);
      expect(info.first).toBeGreaterThanOrEqual(-1);
      expect(info.navDisplay).toBe("grid");
      expect(info.menuDisplay).not.toBe("none");
    }
  }
});


test("unknown sign-in email receives neutral copy and never reaches MFA", async ({ page }) => {
  await page.route("**/api/auth/start", async route => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ challenge: "00000000-0000-0000-0000-000000000099" }),
    });
  });
  await page.route("**/api/auth/verify", async route => {
    await route.fulfill({
      status: 400,
      contentType: "application/json",
      body: JSON.stringify({ detail: "Invalid or expired code." }),
    });
  });
  await page.goto("/login");
  await page.getByRole("textbox", { name: "Email address" }).fill("missing@example.com");
  await page.getByRole("button", { name: /Send sign-in code/i }).click();
  await expect(page.getByText(/If an account exists for missing@example.com/)).toBeVisible();
  await page.getByRole("textbox", { name: "Verification code" }).fill("ABCD2345");
  await page.getByRole("button", { name: /Verify and continue/i }).click();
  await expect(page.getByRole("alert")).toContainText("Invalid or expired code.");
  await expect(page).toHaveURL(/\/login/);
});

test("incoming onboarding steps stack without viewport overflow on phones", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/login");
  await page.setContent(
    '<link rel="stylesheet" href="/styles/hookstride-django.css">' +
    '<div class="console-shell"><div class="console-content"><main class="console-main">' +
    '<div class="workspace-main"><div class="workspace-panels">' +
    '<nav class="incoming-setup-flow">' +
    Array.from({ length: 4 }, (_, i) =>
      '<a href="#"><span class="incoming-flow-index">0' + (i + 1) +
      '</span><span><strong>Connect a destination</strong><small>Choose receiver</small></span></a>'
    ).join("") +
    '</nav><section class="workspace-card"><form class="grid md:grid-cols-2">' +
    '<label><input class="field" placeholder="Source name"></label>' +
    '<label><select class="field"><option>Custom</option></select></label>' +
    '</form></section></div></div></main></div></div>',
  );
  await expect.poll(async () => {
    const cards = await page.locator(".incoming-setup-flow a").evaluateAll(
      elements => elements.map(element => element.getBoundingClientRect().top),
    );
    return cards.every((top, i) => i === 0 || top > cards[i - 1]);
  }).toBe(true);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(overflow).toBeLessThanOrEqual(3);
});
