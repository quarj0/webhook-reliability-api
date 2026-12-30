import { expect, test, type Locator, type Page } from "@playwright/test";

const samples = [
  ["/", "/pricing", "/how-it-works", "/integrations", "/integrations/stripe"],
  ["/docs", "/docs/reference", "/docs/performance", "/compare", "/compare/hookdeck"],
  ["/docs/cli", "/docs/sdks", "/changelog"],
  ["/tools", "/tools/webhook-signature-verifier", "/support", "/terms", "/privacy"],
  ["/integrations/paystack", "/integrations/github", "/integrations/shopify", "/integrations/resend", "/integrations/custom"],
  ["/compare/build-vs-buy", "/compare/svix", "/compare/hook0", "/security", "/security-policy"],
  ["/tools/webhook-signature-generator", "/tools/webhook-payload-validator", "/tools/webhook-retry-calculator", "/tools/idempotency-key-generator", "/guides/at-least-once-delivery-and-idempotency"],
  ["/use-cases", "/use-cases/saas-webhooks", "/use-cases/incoming-webhooks", "/use-cases/booking-order-payment-events"],
  ["/acceptable-use", "/billing-policy", "/cookies", "/data-processing", "/subprocessors"],
] as const;

async function contrast(locator: Locator, pseudo?: "::placeholder") {
  return locator.evaluate((element, pseudoElement) => {
    // Chromium may preserve oklch() in computed Tailwind tokens. Rasterize
    // CSS colors through an sRGB canvas before checking luminance.
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 1;
    const pixel = canvas.getContext("2d")!;
    const channels = (value: string) => {
      pixel.clearRect(0, 0, 1, 1);
      pixel.fillStyle = value;
      pixel.fillRect(0, 0, 1, 1);
      const [r, g, b, a] = pixel.getImageData(0, 0, 1, 1).data;
      return [r, g, b, a / 255];
    };
    const composite = (over: number[], under: number[]) => {
      const opacity = over[3] ?? 1;
      return [0, 1, 2].map(channel => over[channel] * opacity + under[channel] * (1 - opacity));
    };
    const backgrounds: number[][] = [];
    for (let layer: Element | null = element; layer; layer = layer.parentElement) {
      const rgba = channels(getComputedStyle(layer).backgroundColor);
      if (rgba.length >= 3) backgrounds.unshift(rgba);
    }
    const background = backgrounds.reduce((under, over) => composite(over, under), [255, 255, 255]);
    const foreground = composite(channels(getComputedStyle(element, pseudoElement).color), background);
    const luminance = (rgb: number[]) => rgb
      .map(channel => channel / 255)
      .map(channel => channel <= .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4)
      .reduce((sum, channel, index) => sum + channel * [.2126, .7152, .0722][index], 0);
    const light = Math.max(luminance(background), luminance(foreground));
    const dark = Math.min(luminance(background), luminance(foreground));
    return { rate: (light + .05) / (dark + .05), background };
  }, pseudo);
}

async function noViewportOverflow(page: Page) {
  const viewport = page.viewportSize()?.width;
  const location = new URL(page.url()).pathname;
  try {
    await expect.poll(
      () => page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
      { message: `${location} at ${viewport}px should not scroll horizontally` },
    ).toBeLessThanOrEqual(2);
  } catch (error) {
    const bounds = await page.evaluate(() => {
      const viewport = innerWidth;
      const root = document.documentElement;
      const overflow = [...document.body.querySelectorAll("*")]
        .map(node => {
          const rect = node.getBoundingClientRect();
          return { node: node.tagName, id: node.id, className: node.getAttribute("class")?.slice(0, 110), left: rect.left, right: rect.right, size: rect.width };
        })
        .filter(({ right, size }) => right > viewport + 2 && size > 0)
        .slice(0, 15);
      return { viewport, visual: visualViewport?.width, scroll: root.scrollWidth, overflow };
    });
    throw new Error(`${location} at ${viewport}px: ${JSON.stringify(bounds)}`, { cause: error });
  }
}

for (const theme of ["light", "dark"] as const) {
  for (const [index, paths] of samples.entries()) {
    test(`public route group ${index + 1} has readable headings and mobile containment in ${theme} mode`, async ({ browser }) => {
      test.setTimeout(150_000);
      for (const width of [1366, 390, 320]) {
        for (const path of paths) {
          // Isolate each route/device combination. This also discards the
          // large documentation renderer and avoids prior-page layout state.
          const context = await browser.newContext({ viewport: { width, height: 800 }, colorScheme: theme, reducedMotion: "reduce" });
          await context.addInitScript(opposite => localStorage.setItem("webhook-docs-theme", opposite), theme === "dark" ? "light" : "dark");
          await context.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
          try {
            const page = await context.newPage();
            expect((await page.goto(path, { waitUntil: "load" }))?.ok(), path).toBe(true);
            const heading = page.getByRole("heading", { level: 1 }).first();
            await expect(heading, `${path} at ${width}px`).toBeVisible();
            await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
            await expect(page.locator("[data-hs-theme-toggle], .theme-toggle")).toHaveCount(0);
            expect((await contrast(heading)).rate, `${path}: ${theme} heading contrast at ${width}px`).toBeGreaterThanOrEqual(4.5);
            const mastheadAction = page.locator(".public-header-cta");
            if (await mastheadAction.count()) {
              expect((await contrast(mastheadAction)).rate, `${path}: ${theme} masthead action contrast`).toBeGreaterThanOrEqual(4.5);
            }
            await noViewportOverflow(page);
          } finally {
            await context.close();
          }
        }
      }
    });
  }
}

test("the lifecycle canvas and cards change together without reloading or restoring a saved toggle", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("webhook-docs-theme", "dark"));
  await page.emulateMedia({ colorScheme: "light", reducedMotion: "reduce" });
  await page.goto("/how-it-works");
  const canvas = page.locator(".public-lifecycle");
  const flow = page.locator("#flow");
  const title = flow.getByRole("heading", { level: 2 });
  const card = flow.locator("li").first();
  const cta = page.getByRole("link", { name: /Start the technical guide/ });
  for (const theme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: theme });
    await expect(canvas).toHaveCSS("background-color", theme === "light" ? "rgb(240, 238, 235)" : "rgb(9, 9, 11)");
    await expect(card).toHaveCSS("background-color", theme === "light" ? "rgb(255, 255, 255)" : "rgb(17, 17, 20)");
    for (const element of [title, card.locator("p"), cta]) {
      expect((await contrast(element)).rate, `${theme} ${await element.innerText()}`).toBeGreaterThanOrEqual(4.5);
    }
    await flow.screenshot({ path: `test-results/public-source-design/lifecycle-${theme}.png`, animations: "disabled" });
  }
  expect(await page.evaluate(() => localStorage.getItem("webhook-docs-theme"))).toBe("dark");
});

test("sign-in, signup and SSO use OS changes at 320px without a manual toggle or saved override", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("webhook-docs-theme", "dark"));
  await page.setViewportSize({ width: 320, height: 800 });
  for (const path of ["/login", "/login?signup=1", "/login/saml"]) {
    await page.emulateMedia({ colorScheme: "light" });
    await page.goto(path);
    const shell = page.locator(".hs-auth-shell");
    const field = shell.locator("input").first();
    await expect(shell).toHaveCSS("background-color", "rgb(247, 246, 244)");
    await expect(shell.locator("[data-hs-theme-toggle]")).toHaveCount(0);
    await expect.poll(async () => (await contrast(field)).rate, { message: `${path}: readable input` }).toBeGreaterThanOrEqual(4.5);
    if (await field.getAttribute("placeholder")) {
      await expect.poll(async () => (await contrast(field, "::placeholder")).rate, { message: `${path}: readable input placeholder` }).toBeGreaterThanOrEqual(4.5);
    }
    await noViewportOverflow(page);
    await page.emulateMedia({ colorScheme: "dark" });
    await expect(shell).toHaveCSS("background-color", "rgb(9, 9, 11)");
    await expect.poll(async () => (await contrast(field)).rate, { message: `${path}: readable input` }).toBeGreaterThanOrEqual(4.5);
    if (await field.getAttribute("placeholder")) {
      await expect.poll(async () => (await contrast(field, "::placeholder")).rate, { message: `${path}: readable input placeholder` }).toBeGreaterThanOrEqual(4.5);
    }
    await noViewportOverflow(page);
  }
  expect(await page.evaluate(() => localStorage.getItem("webhook-docs-theme"))).toBe("dark");
});

test("sitemap lists canonical public pages and omits account and auth routes", async ({ request }) => {
  const sitemap = await request.get("/sitemap.xml");
  expect(sitemap.ok()).toBe(true);
  const locations = [...(await sitemap.text()).matchAll(/<loc>([^<]+)<\/loc>/g)].map(match => match[1]);
  expect(locations.length).toBe(new Set(locations).size);
  for (const path of ["/", "/docs", "/docs/reference", "/docs/performance", "/docs/cli", "/docs/sdks", "/how-it-works",
    "/integrations", "/integrations/github", "/integrations/shopify", "/integrations/custom",
    "/compare", "/compare/hookdeck", "/pricing", "/tools", "/support", "/terms"]) {
    expect(locations).toContain(`https://hookstride.com${path}`);
  }
  for (const location of locations) {
    const url = new URL(location);
    expect(url.origin).toBe("https://hookstride.com");
    expect(url.pathname).not.toMatch(/^\/(?:api|account|app|dashboard(?:-test)?|login|mfa)(?:\/|$)/);
    expect(url.search + url.hash).toBe("");
  }
  expect(locations).not.toContain("https://hookstride.com/integrations/custom-hmac");
});

test("320px public navigation exposes the same destinations and supports Escape", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 800 });
  await page.goto("/how-it-works");
  const menu = page.getByLabel("Open site navigation");
  const nav = page.getByRole("navigation", { name: "Mobile navigation" });
  await menu.focus();
  await menu.press("Enter");
  await expect(nav.getByRole("link", { name: "Docs" })).toHaveAttribute("href", "/docs");
  await expect(nav.getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/login");
  await nav.getByRole("link", { name: "Docs" }).focus();
  await page.keyboard.press("Escape");
  await expect(nav).not.toBeVisible();
  await expect(menu).toBeFocused();
  await noViewportOverflow(page);
});

for (const theme of ["light", "dark"] as const) {
  test(`narrow acquisition pages contain long fallback-font headings and preserve tools in ${theme}`, async ({ browser }) => {
    const context = await browser.newContext({ viewport: { width: 320, height: 800 }, colorScheme: theme });
    await context.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
    try {
      const page = await context.newPage();
      await page.goto("/compare/build-vs-buy");
      await page.addStyleTag({ content: ".acq-page h1 { font-family: Arial, sans-serif !important; letter-spacing: 0 !important; }" });
      await noViewportOverflow(page);
      const tableRegion = page.getByRole("region", { name: /Hookstride and .* comparison/ });
      await expect(tableRegion.getByRole("table")).toBeVisible();
      expect(await tableRegion.evaluate(element => element.scrollWidth > element.clientWidth)).toBe(true);
      await tableRegion.evaluate(element => { element.scrollLeft = element.scrollWidth; });
      expect(await tableRegion.evaluate(element => element.scrollLeft)).toBeGreaterThan(0);

      await page.goto("/tools/idempotency-key-generator");
      await page.addStyleTag({ content: ".acq-page h1 { font-family: Arial, sans-serif !important; letter-spacing: 0 !important; }" });
      await page.getByRole("button", { name: "Generate key" }).click();
      await expect(page.locator(".acq-code pre")).toHaveText(/^[a-f0-9-]{36}$/);
      await noViewportOverflow(page);
    } finally { await context.close(); }
  });
}

test("changelog release cards and links remain readable in both system themes", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  for (const theme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: theme, reducedMotion: "reduce" });
    for (const width of [1366, 390, 320]) {
      await page.setViewportSize({ width, height: 800 });
      await page.goto("/changelog");
      await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
      const entry = page.getByRole("region", { name: "Released updates" }).locator("article").first();
      for (const locator of [
        entry.locator("h3"), entry.locator(".changelog-category"), entry.locator(".changelog-summary"),
        entry.locator(".changelog-highlights li").first(), entry.locator(".changelog-links a").first(),
      ]) {
        expect((await contrast(locator)).rate, `${theme} at ${width}px`).toBeGreaterThanOrEqual(4.5);
      }
      await noViewportOverflow(page);
      const permalink = entry.getByRole("link", { name: /Permalink to / });
      await permalink.focus();
      await expect(permalink).toBeFocused();
      await expect(permalink).toHaveCSS("outline-style", "solid");
      await page.screenshot({ path: `test-results/public-source-design/changelog-${theme}-${width}.png`, fullPage: true });
    }
  }
});
