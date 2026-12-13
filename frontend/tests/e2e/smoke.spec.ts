import { expect, test } from "@playwright/test";
import { pasteCode } from "../helpers/paste-code";

test(
  "public pages have distinct crawlable metadata and social previews",
  { tag: "@device-independent" },
  async ({ request }) => {
    const descriptions = new Set<string>();
    for (const path of [
      "/",
      "/docs",
      "/docs/reference",
      "/how-it-works",
      "/integrations",
      "/support",
    ]) {
      const response = await request.get(path);
      expect(response.status(), path).toBe(200);
      expect(response.headers()["x-robots-tag"] ?? "").not.toMatch(
        /\bnoindex\b/i,
      );

      const html = await response.text();
      const robotsTag =
        html.match(/<meta\b[^>]*\bname="robots"[^>]*>/i)?.[0] ?? "";
      const canonicalTag =
        html.match(/<link\b[^>]*\brel="canonical"[^>]*>/i)?.[0] ?? "";
      expect(robotsTag, path).not.toMatch(/\bnoindex\b/i);
      const expectedCanonical =
        path === "/"
          ? "https://hookstride.com"
          : `https://hookstride.com${path}`;
      expect(canonicalTag, path).toContain(`href="${expectedCanonical}"`);
      expect(canonicalTag, path).not.toContain("voteeasy.net");
      expect(html, path).toContain(
        'property="og:url" content="' + expectedCanonical + '"',
      );
      expect(html, path).toContain(
        'name="twitter:card" content="summary_large_image"',
      );
      expect(html, path).toContain(
        "https://hookstride.com/images/hookstride-social.png",
      );
      const description = html.match(
        /<meta\b[^>]*\bname="description"[^>]*content="([^"]+)"/i,
      )?.[1];
      expect(description, path).toBeTruthy();
      expect(
        descriptions.has(description!),
        path + " must describe its own content",
      ).toBe(false);
      descriptions.add(description!);
      if (path === "/") {
        expect(description).toContain("webhook delivery platform with signed requests");
        expect(html).toContain("Webhook Delivery Platform");
        const json = html.match(
          /<script type="application\/ld\+json">([\s\S]*?)<\/script>/,
        )?.[1];
        expect(
          JSON.parse(json!)["@graph"].some(
            (item: { "@type": string }) =>
              item["@type"] === "SoftwareApplication",
          ),
        ).toBe(true);
      }
    }
    const image = await request.get("/images/hookstride-social.png");
    expect(image.status()).toBe(200);
    expect(image.headers()["content-type"]).toContain("image/png");
  },
);

test(
  "security headers and cross-origin request protection",
  { tag: "@device-independent" },
  async ({ request }) => {
    const home = await request.get("/");
    expect(home.status()).toBe(200);
    const csp = home.headers()["content-security-policy"] ?? "";
    expect(csp).toContain("frame-ancestors 'none'");
    expect(csp).toContain("object-src 'none'");
    expect(csp).toContain("base-uri 'self'");
    expect(csp).toContain("script-src-attr 'none'");
    expect(home.headers()["x-frame-options"]).toBe("DENY");
    expect(home.headers()["x-content-type-options"]).toBe("nosniff");
    expect(home.headers()["referrer-policy"]).toBe("no-referrer");
    const login = await request.get("/login");
    expect(login.headers()["cache-control"]).toContain("no-store");
    const crossSite = await request.post("/api/auth/logout", {
      headers: {
        Origin: "https://malicious.example",
        "Sec-Fetch-Site": "cross-site",
      },
    });
    expect(crossSite.status()).toBe(403);
    expect(crossSite.headers()["cache-control"]).toContain("no-store");
  },
);

test("landing page and sign-in are accessible", async ({ page }) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: /Webhook infrastructure\s*for both directions\./i, level: 1 }),
  ).toBeVisible();
  await page
    .getByRole("link", { name: /Get started for free/i })
    .first()
    .click();
  await expect(page).toHaveURL(/\/login$/);
  await expect(
    page.getByRole("heading", { name: "Sign in to your workspace" }),
  ).toBeVisible();
});

test("email verification transitions privileged members to MFA", async ({
  page,
}) => {
  await page.route("**/api/auth/start", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        challenge: "00000000-0000-0000-0000-000000000001",
      }),
    });
  });
  await page.route("**/api/auth/verify", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ requires_mfa: true, enrollment_required: false }),
    });
  });
  await page.route("**/api/auth/mfa/status", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ pending: true, enrollment_required: false }),
    });
  });
  await page.goto("/login");
  await page
    .getByRole("textbox", { name: "Email address" })
    .fill("owner@example.com");
  await page.getByRole("button", { name: /Send sign-in code/i }).click();
  await expect(
    page.getByRole("heading", { name: "Verify your email" }),
  ).toBeVisible();
  await page.getByRole("textbox", { name: "Digit 1 of 8" }).focus();
  await page.keyboard.type("ABCD2345");
  await page.getByRole("button", { name: /Verify and continue/i }).click();
  await expect(page).toHaveURL(/\/mfa/);
  await expect(
    page.getByRole("heading", { name: "Two-step verification" }),
  ).toBeVisible();
});

test("new MFA enrollment renders a scannable QR and downloadable recovery codes", async ({
  page,
}) => {
  await page.route("**/api/auth/mfa/status", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ pending: true, enrollment_required: true }),
    });
  });
  await page.route("**/api/auth/mfa/enroll", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        uri: "otpauth://totp/Hookstride%3Aowner%40example.com?secret=JBSWY3DPEHPK3PXP&issuer=Hookstride",
        secret: "JBSWY3DPEHPK3PXP",
      }),
    });
  });
  await page.route("**/api/auth/mfa/complete", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        success: true,
        recovery_codes: ["0123456789abcdef", "abcdef0123456789"],
      }),
    });
  });
  await page.goto("/mfa");
  await expect(
    page.getByRole("heading", { name: "Set up your authenticator" }),
  ).toBeVisible();
  await expect(
    page.getByRole("img", { name: "Authenticator enrollment QR code" }),
  ).toBeVisible();
  await expect(page.getByText("JBSWY3DPEHPK3PXP")).toBeVisible();
  await page.getByRole("button", { name: "Switch to dark mode" }).click();
  await pasteCode(
    page.getByRole("textbox", { name: "Verification or recovery code" }),
    "123456",
  );
  const secretDialog = page.getByRole("dialog", {
    name: "Save your recovery codes",
  });
  await expect(secretDialog).toBeVisible();
  await expect(secretDialog.locator("code")).toContainText("0123456789abcdef");
  await expect(secretDialog.locator("code")).toContainText("abcdef0123456789");
  await page.keyboard.press("Escape");
  await expect(secretDialog).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - innerWidth,
  );
  expect(
    overflow,
    "recovery modal should not overflow mobile screens",
  ).toBeLessThanOrEqual(3);
  const download = page.waitForEvent("download");
  await secretDialog.getByRole("button", { name: "Download codes" }).click();
  const file = await download;
  expect(file.suggestedFilename()).toBe("hookstride-recovery-codes.txt");
  await secretDialog.getByRole("button", { name: "Done" }).click();
  await expect(secretDialog).toHaveCount(0);
});

test("authentication errors are visible and do not reveal raw access tokens", async ({
  page,
}) => {
  await page.route("**/api/auth/start", async (route) => {
    await route.fulfill({
      status: 503,
      contentType: "application/json",
      body: JSON.stringify({ detail: "Authentication service unavailable." }),
    });
  });
  await page.goto("/login");
  await page
    .getByRole("textbox", { name: "Email address" })
    .fill("test@example.com");
  await page.getByRole("button", { name: /Send sign-in code/i }).click();
  await expect(page.locator('.form-error[role="alert"]')).toContainText(
    "Authentication service unavailable.",
  );
  await expect(page).not.toHaveURL(/\/dashboard/);
});

test("native documentation pages are available without a session", async ({
  page,
}) => {
  await page.goto("/docs");
  await expect(
    page.getByRole("heading", { name: "Webhook documentation", level: 1 }),
  ).toBeVisible();
  await expect(
    page.locator(
      '#reference [data-endpoint-card][data-search*="/control/v1/auth/email/start/"]',
    ),
  ).toHaveCount(1);
  await expect(page.locator("#guide-receive-django-view")).toContainText(
    "X-Webhook-Signature",
  );
  await page.goto("/how-it-works");
  await expect(
    page.getByRole("heading", { name: /How webhook delivery works/i }),
  ).toBeVisible();
  await page.goto("/support");
  await expect(
    page.getByRole("heading", { name: "Hookstride support", level: 1 }),
  ).toBeVisible();
});

const legalPolicies = [
  ["/terms", "Terms of Service"],
  ["/privacy", "Privacy Policy"],
  ["/billing-policy", "Billing and Refund Policy"],
  ["/acceptable-use", "Acceptable Use Policy"],
  ["/cookies", "Cookie and Storage Policy"],
  ["/data-processing", "Data Processing Addendum"],
  ["/subprocessors", "Service Providers and Subprocessors"],
  ["/security-policy", "Security and Vulnerability Reporting"],
] as const;

for (const [group, policies] of [
  ["core", legalPolicies.slice(0, 4)],
  ["additional", legalPolicies.slice(4)],
] as const) {
  test(
    "legal policies have readable pages, dates and cross-navigation: " + group,
    async ({ page }) => {
      for (const [route, heading] of policies) {
        await page.goto(route);
        await expect(
          page.getByRole("heading", { name: heading, exact: true }),
        ).toBeVisible();
        const revised = [
          "/privacy",
          "/cookies",
          "/data-processing",
          "/subprocessors",
        ].includes(route);
        await expect(
          page.getByText(
            route === "/cookies"
              ? "Last updated 3 December 2026"
              : `Last updated ${revised ? "8" : "3"} November 2026`,
          ),
        ).toBeVisible();
        await expect(
          page
            .getByRole("navigation", { name: "Legal and policy pages" })
            .getByRole("link"),
        ).toHaveCount(8);
        await expect(
          page.locator("main article.page-copy section").first(),
        ).toBeVisible();
        await expect(
          page.getByRole("link", { name: "Support" }).last(),
        ).toBeVisible();

        // Check the policy-specific clauses on the same visit.
        if (route === "/terms") {
          await expect(
            page.getByText("Delivery is asynchronous and at least once"),
          ).toBeVisible();
        } else if (route === "/privacy") {
          await expect(
            page.getByText("365-day default", { exact: false }),
          ).toBeVisible();
        } else if (route === "/cookies") {
          await expect(
            page.getByRole("heading", { name: "Sign-in and security" }),
          ).toBeVisible();
          await expect(
            page.getByText(
              /authentication cookies maintain your signed-in session/i,
            ),
          ).toBeVisible();
        } else if (route === "/billing-policy") {
          await expect(
            page.getByText("14 calendar days", { exact: false }),
          ).toBeVisible();
          await expect(page.getByRole("heading", { name: "Frequently asked billing questions" })).toBeVisible();
          await expect(page.getByText("Returning to Billing does not confirm a charge.", { exact: false })).toBeVisible();
          await expect(page.getByText("There are no automatic postpaid overage charges.", { exact: false })).toBeVisible();
          await expect(page.getByText("A displayed estimate or proposed offer is not a confirmed charge.", { exact: false })).toBeVisible();
        }
      }
    },
  );
}

test("full API reference includes both credential families", async ({
  page,
}) => {
  await page.goto("/docs/reference");
  await expect(
    page.getByRole("heading", { name: "Endpoints and request formats" }),
  ).toBeVisible();
  await expect(
    page.getByText("/api/v1/events/", { exact: true }).first(),
  ).toBeVisible();
  await expect(
    page.getByText("/control/v1/auth/email/start/", { exact: true }),
  ).toBeVisible();
});

test("Django-style documentation retains theme, mobile navigation and endpoint search", async ({
  page,
}, testInfo) => {
  await page.goto("/docs/reference");
  const docs = page.locator(".docs-app");
  await expect(docs).toBeVisible();
  await expect(page.locator(".sidebar")).toHaveCount(1);
  const switchTheme = page.getByRole("button", { name: "Switch to dark mode" });
  await switchTheme.click();
  await expect(docs).toHaveAttribute("data-theme", "dark");
  await expect(
    page.getByRole("button", { name: "Switch to light mode" }),
  ).toBeVisible();

  const search = page.getByRole("searchbox", { name: "Search API endpoints" });
  await search.fill("zzz-no-such-endpoint");
  await expect(page.locator("[data-endpoint-card]:visible")).toHaveCount(0);
  await expect(page.getByText("No matching endpoints.")).toBeVisible();
  await search.fill("/api/v1/events/");
  await expect(
    page.locator("[data-endpoint-card]:visible").first(),
  ).toBeVisible();
  await search.clear();
  const firstEndpoint = page.locator("[data-endpoint-card]").first();
  await firstEndpoint.locator("summary").click();
  await firstEndpoint.getByRole("button", { name: "JavaScript" }).click();
  await expect(
    firstEndpoint.locator('[data-snippet="javascript"]'),
  ).toBeVisible();
  await firstEndpoint.getByRole("button", { name: "Python" }).click();
  await expect(firstEndpoint.locator('[data-snippet="python"]')).toBeVisible();

  if (testInfo.project.name.includes("mobile")) {
    const menu = page.getByRole("button", { name: "Toggle navigation" });
    await menu.click();
    await expect(menu).toHaveAttribute("aria-expanded", "true");
    await expect(page.locator(".docs-app")).toHaveClass(/nav-open/);
    await page
      .getByRole("button", { name: "Close documentation menu" })
      .click();
    await expect(menu).toHaveAttribute("aria-expanded", "false");
  }
});

const viewportRoutes = [
  "/",
  "/login",
  "/docs",
  "/docs/reference",
  "/how-it-works",
  "/support",
  "/privacy",
  "/terms",
  "/billing-policy",
  "/acceptable-use",
  "/cookies",
  "/data-processing",
  "/subprocessors",
  "/security-policy",
];

for (const [group, routes] of [
  ["application", viewportRoutes.slice(0, 6)],
  ["policies", viewportRoutes.slice(6)],
] as const) {
  test(
    "production routes do not overflow the viewport: " + group,
    async ({ page }) => {
      test.setTimeout(60_000);
      for (const route of routes) {
        await page.goto(route);
        const overflow = await page.evaluate(
          () =>
            Math.max(
              document.documentElement.scrollWidth,
              document.body.scrollWidth,
            ) - window.innerWidth,
        );
        expect(
          overflow,
          route + " should not create horizontal document scrolling",
        ).toBeLessThanOrEqual(3);
      }
    },
  );
}

test("production docs visual framework remains accessible and theme survives navigation", async ({
  page,
}) => {
  await page.goto("/docs");
  await expect(page.locator(".docs-app .sidebar")).toHaveCount(1);
  await expect(page.locator(".docs-app .hero-art")).toHaveCount(1);
  const sidebarColor = await page
    .locator(".docs-app .sidebar")
    .evaluate((element) => getComputedStyle(element).backgroundColor);
  expect(sidebarColor).toBe("rgb(23, 37, 50)");
  const headingFont = await page
    .locator(".docs-app .hero h1")
    .evaluate((element) => getComputedStyle(element).fontFamily);
  expect(headingFont).toContain("Space Grotesk");
  await expect(
    page.getByRole("heading", { name: "Webhook documentation", level: 1 }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Switch to dark mode" }).click();
  await page.goto("/docs/reference");
  await expect(page.locator(".docs-app")).toHaveAttribute("data-theme", "dark");
  await page.getByRole("button", { name: "Switch to light mode" }).click();
});

test("Frontend: contact page contains the complete support workflow", async ({
  page,
}) => {
  await page.goto("/support");
  await expect(
    page.getByRole("heading", { name: "Hookstride support", level: 1 }),
  ).toBeVisible();
  await expect(page.locator(".contact-topic")).toHaveCount(3);
  await expect(page.locator(".contact-hero-aside")).toHaveCount(1);
  await expect(page.locator(".contact-detail-card")).toHaveCount(2);
  await expect(
    page.getByRole("heading", { name: "Send us a message" }),
  ).toBeVisible();
  await expect(
    page.getByRole("combobox", { name: "What can we help with?" }),
  ).toBeVisible();
  await page.route("**/api/support", async (route) => {
    const data = route.request().postDataJSON();
    expect(data.topic).toBe("billing");
    expect(data.name).toBe("Jane Example");
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ detail: "Sent." }),
    });
  });
  await page.getByLabel("Full name").fill("Jane Example");
  await page.getByLabel("Email", { exact: true }).fill("jane@example.com");
  await page
    .getByRole("combobox", { name: "What can we help with?" })
    .selectOption("billing");
  await page
    .getByLabel("Message")
    .fill("Need help with a staging project billing transaction.");
  await page.getByRole("button", { name: /Send message/i }).click();
  await expect(page.getByRole("status")).toContainText(
    "Your message has been submitted",
  );
});

test("Frontend: passwordless screen reproduces content and registration flow", async ({
  page,
}) => {
  await page.goto("/login");
  await expect(page.locator(".auth-intro")).toContainText(
    "Reliable webhook infrastructure for event-driven applications. Sign in securely without a password.",
  );
  await expect(page.locator(".auth-points span")).toHaveCount(3);
  await expect(page.locator(".auth-card .small-kicker")).toHaveText(
    "WELCOME BACK",
  );
  await expect(
    page
      .locator(".auth-intro h1")
      .evaluate((node) => getComputedStyle(node).fontWeight),
  ).resolves.toBe("700");
  await page.getByRole("link", { name: /Create a workspace/i }).click();
  await expect(page).toHaveURL(/\/login\?signup=1/);
  await expect(
    page.getByRole("heading", { name: "Start sending webhooks" }),
  ).toBeVisible();
  await expect(
    page.getByRole("textbox", { name: "Workspace name" }),
  ).toBeVisible();
  await expect(
    page.getByRole("textbox", { name: "Workspace name" }),
  ).toHaveAttribute("required", "");
  await expect(
    page.getByRole("link", { name: "Terms of Service" }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Acceptable Use Policy" }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Privacy Policy" }),
  ).toBeVisible();
});

test("Frontend: full documentation and signed webhook quickstart appear on one page", async ({
  page,
}) => {
  await page.goto("/docs");
  await expect(
    page.getByRole("heading", { name: "Send your first signed webhook" }),
  ).toBeVisible();
  await expect(page.locator("#quickstart .step")).toHaveCount(3);
  await expect(page.locator("#quickstart .step").first()).toContainText(
    "Create an account",
  );
  await expect(
    page.getByRole("heading", { name: "The API reference" }),
  ).toBeVisible();
  await expect(
    page.locator("#reference [data-endpoint-card]").first(),
  ).toBeAttached();
  await expect(
    page.getByRole("searchbox", { name: "Search API endpoints" }),
  ).toBeVisible();
  await expect(page.locator(".docs-app .sidebar")).toHaveCSS(
    "background-color",
    "rgb(23, 37, 50)",
  );
});

test("Frontend: Google OAuth is available on both registration and login", async ({
  page,
}) => {
  for (const [url, label, target] of [
    ["/login", "Continue with Google", "/api/auth/google/start"],
    [
      "/login?signup=1",
      "Create account with Google",
      "/api/auth/google/start?intent=signup",
    ],
  ]) {
    await page.goto(url);
    const google = page.getByRole("link", { name: label });
    await expect(google).toBeVisible();
    await expect(google).toHaveAttribute("href", target);
    await expect(page.locator(".auth-card .auth-divider")).toContainText("or");
  }
});

test("Frontend: integration snippets use the original dark code containers", async ({
  page,
}) => {
  await page.goto("/docs#send-events");
  const pre = page.locator("#send-events pre.guide-code").first();
  await expect(pre).toBeVisible();
  await expect(pre).toHaveCSS("background-color", "rgb(16, 29, 42)");
  await expect(pre).toHaveCSS("overflow-x", "auto");
  await expect(pre.locator("code")).toContainText("curl -X POST");
  await expect(
    page.getByRole("button", { name: "Copy receiver cURL example" }),
  ).toBeVisible();
});

test("Frontend: sign-in and signup cards fit desktop and mobile without hidden Google controls", async ({
  page,
}) => {
  for (const viewport of [
    { width: 1022, height: 692 },
    { width: 390, height: 844 },
  ]) {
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
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - window.innerWidth,
      );
      expect(
        overflow,
        route + " should not overflow horizontally",
      ).toBeLessThanOrEqual(3);
    }
  }
});

test("frontend-owned styles render the homepage and pricing layout", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator(".site-nav")).toHaveCSS("display", "flex");
  const headerPosition =
    (page.viewportSize()?.width ?? 1024) <= 750 ? "relative" : "sticky";
  await expect(page.locator(".site-header")).toHaveCSS("position", headerPosition);
  await expect(page.locator(".hero-grid")).toHaveCSS("display", "grid");
  await expect(page.locator("#pricing .plan-feature-list").first()).toHaveCSS("display", "grid");
  await expect(page.locator("#pricing .plan-feature-list").first()).toHaveCSS("list-style-type", "none");
});

for (const route of ["/docs", "/docs/reference"]) {
  test(`Frontend: ${route} includes a bottom page footer`, async ({
    page,
    isMobile,
  }) => {
    await page.setViewportSize(
      isMobile ? { width: 390, height: 844 } : { width: 1022, height: 692 },
    );
    await page.goto(route, { waitUntil: "domcontentloaded" });

    const footer = page.locator(".docs-app .page-footer");
    await expect(footer).toHaveCount(1);
    await expect(footer).toContainText("Hookstride");
    await expect(footer).toContainText("Built for dependable systems");
    await expect(footer.getByRole("link", { name: "Privacy" })).toHaveAttribute(
      "href",
      "/privacy",
    );
    await expect(footer.getByRole("link", { name: "Terms" })).toHaveAttribute(
      "href",
      "/terms",
    );
    await expect(footer.getByRole("link", { name: "Support" })).toHaveAttribute(
      "href",
      "/support",
    );
    await expect(
      footer.getByRole("link", { name: /Back to top/i }),
    ).toHaveAttribute(
      "href",
      route === "/docs" ? "#overview" : "/docs#overview",
    );
    await expect(page.locator(".docs-app .sidebar-footer")).toHaveCount(1);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(
      overflow,
      route + " footer should not cause horizontal overflow",
    ).toBeLessThanOrEqual(3);
  });
}

test("theme preference persists across docs, public, auth and browser refresh", async ({
  page,
}) => {
  await page.goto("/docs");
  const toggle = page.getByRole("button", { name: "Switch to dark mode" });
  await expect(toggle).toBeVisible();
  await toggle.click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.locator(".docs-app")).toHaveAttribute("data-theme", "dark");
  await expect(page.locator(".docs-app")).toHaveCSS(
    "background-color",
    "rgb(16, 27, 39)",
  );
  await expect(
    page.getByRole("button", { name: "Switch to light mode" }),
  ).toHaveAttribute("aria-pressed", "true");
  expect(
    await page.evaluate(() => localStorage.getItem("webhook-docs-theme")),
  ).toBe("dark");

  await page.goto("/support");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(
    page.getByRole("button", { name: "Switch to light mode" }),
  ).toBeVisible();
  await expect(page.locator(".public-site .site-header")).toHaveCSS(
    "background-color",
    "rgba(22, 37, 51, 0.97)",
  );

  await page.goto("/login?signup=1");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(
    page.getByRole("button", { name: "Switch to light mode" }),
  ).toBeVisible();
  await expect(page.locator(".auth-page .auth-card")).toHaveCSS(
    "background-color",
    "rgb(28, 45, 61)",
  );

  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByRole("button", { name: "Switch to light mode" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await expect(page.locator(".auth-page .auth-card")).toHaveCSS(
    "background-color",
    "rgb(255, 255, 255)",
  );
  await page.goto("/docs/reference");
  await expect(
    page.getByRole("button", { name: "Switch to dark mode" }),
  ).toBeVisible();
  await expect(page.locator(".docs-app")).toHaveAttribute(
    "data-theme",
    "light",
  );
});

test(
  "every page exposes the Hookstride mark favicon from the root layout",
  { tag: "@device-independent" },
  async ({ request }) => {
    const icon = await request.get("/mark.svg");
    expect(icon.ok()).toBeTruthy();
    expect(icon.headers()["content-type"]).toContain("image/svg+xml");
    expect(await icon.text()).toContain('viewBox="0 0 64 64"');
    for (const route of [
      "/",
      "/docs",
      "/docs/reference",
      "/login",
      "/login?signup=1",
      "/support",
    ]) {
      const response = await request.get(route);
      expect(response.ok(), route).toBeTruthy();
      const html = await response.text();
      const head =
        html.match(/<head(?:\s[^>]*)?>([\s\S]*?)<\/head>/i)?.[1] ?? "";
      const link = (head.match(/<link\b[^>]*>/gi) ?? []).find(
        (value) =>
          /\srel=["']icon["']/i.test(value) &&
          /\shref=["']\/mark\.svg["']/i.test(value),
      );
      expect(
        link,
        route + " must expose the favicon in the HTML head",
      ).toBeDefined();
      expect(link).toMatch(/\stype=["']image\/svg\+xml["']/i);
      const href = link!.match(/\shref=["']([^"']+)["']/i)![1];
      expect(new URL(href, response.url()).pathname).toBe("/mark.svg");
    }
  },
);

test("favicon remains present in the rendered browser head", async ({
  page,
}) => {
  await page.goto("/");
  const icon = page.locator('head link[rel="icon"][href="/mark.svg"]').first();
  await expect(icon).toHaveAttribute("type", "image/svg+xml");
  expect(
    new URL(await icon.evaluate((link) => (link as HTMLLinkElement).href))
      .pathname,
  ).toBe("/mark.svg");
});

test("mobile theme toggle is keyboard accessible and does not overflow header", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  for (const route of ["/", "/login", "/docs"]) {
    await page.goto(route);
    const toggle = page.getByRole("button", { name: "Switch to dark mode" });
    await expect(toggle).toBeVisible();
    const bounds = await toggle.boundingBox();
    expect(bounds).not.toBeNull();
    expect(bounds!.x).toBeGreaterThanOrEqual(0);
    expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(390);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - innerWidth,
    );
    expect(overflow).toBeLessThanOrEqual(3);
  }
});

test("Vinext hydration fallback: theme and mobile docs drawer work without React chunks", async ({
  page,
  request,
}) => {
  // Allow for multiple navigations on the resource-limited CI runner.
  test.setTimeout(60_000);
  const script = await request.get("/js/hookstride-interactions.js");
  expect(script.ok()).toBeTruthy();
  expect(script.headers()["content-type"]).toMatch(/javascript/);
  expect(await script.text()).toContain("data-hs-docs-menu");

  // Simulate the reported Vinext problem: SSR HTML and the native bootstrap
  // load, but the React hydration chunks never become available.
  await page.route(/\/_next\/static\/.*\.js(?:\?.*)?$/, (route) =>
    route.abort(),
  );
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/docs");
  await expect(page.locator(".docs-app")).toBeVisible();
  await expect(
    page.locator('script[src="/js/hookstride-interactions.js"]'),
  ).toHaveCount(1);

  const toggle = page.locator("[data-hs-theme-toggle]").first();
  await expect(toggle).toHaveAttribute("aria-label", "Switch to dark mode");
  await toggle.click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.locator(".docs-app")).toHaveAttribute("data-theme", "dark");
  expect(
    await page.evaluate(() => localStorage.getItem("webhook-docs-theme")),
  ).toBe("dark");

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

test("dark mode keeps marketing, pricing and how-it-works text readable", async ({
  page,
}) => {
  await page.goto("/how-it-works");
  await page.getByRole("button", { name: "Switch to dark mode" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");

  // Read the rendered foreground and nearest nontransparent background, not
  // a hard-coded CSS declaration. This guards against future stylesheet edits
  // reintroducing low-contrast text onto dark Next.js/Vinext cards.
  async function contrastFor(selector: string): Promise<number> {
    const element = page.locator(selector).first();
    await expect(element, selector + " should be visible").toBeVisible();
    return element.evaluate((node) => {
      const channels = (value: string): number[] => {
        const match = value.match(
          /^rgba?\(\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)/,
        );
        if (!match) throw new Error("Cannot parse browser color: " + value);
        return match.slice(1, 4).map(Number);
      };
      const luminance = (value: number[]) => {
        const rgb = value
          .map((channel) => channel / 255)
          .map((channel) =>
            channel <= 0.04045
              ? channel / 12.92
              : ((channel + 0.055) / 1.055) ** 2.4,
          );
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
      if (!background)
        throw new Error("No opaque background for " + node.tagName);
      const a = luminance(foreground);
      const b = luminance(background);
      return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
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
    expect(
      await contrastFor(selector),
      selector + " needs >= 4.5:1 contrast",
    ).toBeGreaterThanOrEqual(4.5);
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
    expect(
      await contrastFor(selector),
      selector + " needs >= 4.5:1 contrast",
    ).toBeGreaterThanOrEqual(4.5);
  }
});

test("mobile workspace shell fits viewport and the navigation can expand", async ({
  page,
}) => {
  await page.goto("/login");
  const viewportMeta = await page
    .locator('meta[name="viewport"]')
    .first()
    .getAttribute("content");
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
        "</nav></aside>",
        '<div class="console-content">',
        '<header class="console-topbar"><strong>Production</strong></header>',
        '<main class="console-main"><div class="workspace-main">',
        "<h1>Incoming webhooks</h1>",
        '<section class="incoming-setup-flow">',
        '<a href="#">Connect a sender</a><a href="#">Choose a destination</a>',
        '<a href="#">Configure routing</a><a href="#">Test the webhook</a>',
        "</section>",
        '<section class="workspace-card"><h2>Connect a sender</h2>',
        '<form class="workspace-form-grid">',
        '<label class="workspace-field">Source name<input value="Device telemetry" /></label>',
        '<label class="workspace-field">Provider<select><option>custom</option></select></label>',
        '</form><pre>{"large":"' + "x".repeat(1000) + '"}</pre>',
        "</section></div></main></div></div>",
      ].join("");
    });
    const info = await page.evaluate(() => ({
      overflow: document.documentElement.scrollWidth - innerWidth,
      sidebar: document
        .querySelector(".console-sidebar")!
        .getBoundingClientRect().width,
      first: document.querySelector(".console-sidebar")!.getBoundingClientRect()
        .left,
      menuDisplay: getComputedStyle(
        document.querySelector(".console-mobile-menu")!,
      ).display,
      navDisplay: getComputedStyle(document.querySelector(".console-nav")!)
        .display,
    }));
    expect(
      info.overflow,
      "workspace horizontal overflow at " + width,
    ).toBeLessThanOrEqual(3);
    if (width <= 900) {
      expect(
        info.sidebar,
        "sidebar should span mobile viewport",
      ).toBeGreaterThanOrEqual(width - 3);
      expect(info.first).toBeGreaterThanOrEqual(-1);
      expect(info.navDisplay).toBe("grid");
      expect(info.menuDisplay).not.toBe("none");
    }
  }
});

test(
  "live delivery overview rejects unauthenticated and invalid projects",
  { tag: "@device-independent" },
  async ({ request }) => {
    const invalid = await request.get("/api/projects/not-a-uuid/overview");
    expect(invalid.status()).toBe(400);
    expect(invalid.headers()["cache-control"]).toContain("no-store");

    const unauthenticated = await request.get(
      "/api/projects/11111111-1111-4111-8111-111111111111/overview",
    );
    expect(unauthenticated.status()).toBe(401);
    expect(unauthenticated.headers()["cache-control"]).toContain("no-store");
  },
);


test("FastAPI is the primary receiving example and Django remains expandable", async ({ page }) => {
  await page.goto("/docs#receive-webhooks");
  const receiver = page.locator("#receive-webhooks");
  await expect(receiver.locator("#guide-receive-fastapi")).toBeVisible();
  await expect(receiver.locator("#guide-receive-fastapi")).toContainText("Durable receipt not configured");
  const django = receiver.locator("#django-receiver-example");
  await expect(django).not.toHaveAttribute("open", "");
  await expect(django.locator("#guide-receive-django-view")).toBeHidden();
  await django.locator("summary").click();
  await expect(django.locator("#guide-receive-django-view")).toBeVisible();
  await expect(django.locator("#guide-receive-django-model")).toBeVisible();
  await expect(django.locator("#guide-receive-django-url")).toBeVisible();
  await expect(receiver.locator("details > summary").first()).toHaveText("Django / Python receiver example");
});

test("API reference explains request throttling, allowance and recovery", async ({ page }) => {
  await page.goto("/docs/reference");
  const errors = page.locator("#errors");
  await expect(errors.getByRole("heading", { name: "Request rate limits" })).toBeVisible();
  await expect(errors.getByText(/600 requests per minute per project/)).toBeVisible();
  await expect(errors.getByText(/honor the Retry-After header/)).toBeVisible();
  await expect(errors.getByText(/EVENT_QUOTA_EXCEEDED/)).toBeVisible();
  await expect(errors.getByText(/reuse its original idempotency key/)).toBeVisible();
  await expect(errors.getByRole("link", { name: "Privacy Policy" })).toHaveAttribute("href", "/privacy");
});

test("pricing links to platform limits without promising production configuration", async ({ page }) => {
  await page.goto("/#pricing");
  await page.getByRole("link", { name: "Read platform limits and delivery behavior" }).click();
  await expect(page).toHaveURL(/\/docs\/platform-limits$/);
  await expect(page.getByRole("heading", { name: "Platform limits and delivery behavior" })).toBeVisible();
  await expect(page.getByText("256 KiB by default.", { exact: true })).toBeVisible();
  await expect(page.getByText(/not guaranteed limits for every deployment or project/)).toBeVisible();
  await expect(page.getByText(/Delivery is asynchronous and at least once/)).toBeVisible();
  await expect(page.getByRole("link", { name: "service status", exact: true })).toBeVisible();
});
