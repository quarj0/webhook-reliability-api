import { createHmac } from "node:crypto";
import { expect, test } from "@playwright/test";

if (process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE) {
  test.use({ launchOptions: { executablePath: process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE } });
}

test("docs workbench is local, safe, and does not replace canonical guides", async ({ page }) => {
  const externalRequests: string[] = [];
  await page.route("**/*", (route) => {
    const request = route.request();
    if (new URL(request.url()).hostname !== "127.0.0.1") {
      externalRequests.push(request.url());
      return route.abort();
    }
    if (request.method() === "POST") throw new Error("Docs must not submit requests");
    return route.continue();
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/docs", { waitUntil: "domcontentloaded" });
  const workbench = page.locator("#interactive-workbench");
  await expect(workbench).toBeVisible();
  await expect(workbench.locator("pre code")).toContainText("DESTINATION_UUID");
  await expect(workbench.locator("pre code")).toContainText("/api/v2/events/");
  await workbench.getByLabel("event_type").fill("bad' $(echo nope)");
  await expect(workbench.getByRole("button", { name: "Copy", exact: true })).toBeDisabled();
  await expect(workbench.locator("pre code")).not.toContainText("echo nope");
  await workbench.getByLabel("event_type").fill("invoice.paid");
  await workbench.getByRole("button", { name: "Python" }).click();
  await expect(workbench.locator("pre code")).toContainText('"endpoint": "DESTINATION_UUID"');
  await expect(workbench.getByRole("button", { name: "Copy", exact: true })).toBeEnabled();

  await workbench.getByRole("button", { name: "HMAC Verifier" }).click();
  const secret = "local-example";
  const timestamp = "1766304000";
  const raw = '{"test":true}';
  await expect(workbench.getByLabel("Signing secret")).toHaveAttribute("type", "password");
  await workbench.getByLabel("Signing secret").fill(secret);
  await workbench.getByLabel("Timestamp header").fill(timestamp);
  await workbench.getByLabel("Raw JSON body").fill(raw);
  const tag = "v1=" + createHmac("sha256", secret).update(`${timestamp}.${raw}`).digest("hex");
  await expect(workbench.getByText(tag)).toBeVisible();
  await workbench.getByLabel("Sample signature header").fill(tag);
  await workbench.getByRole("button", { name: "Verify sample signature" }).click();
  await expect(workbench.getByRole("status")).toHaveText("Signature matches the sample.");
  await workbench.getByLabel("Sample signature header").fill("v1=" + "0".repeat(64));
  await workbench.getByRole("button", { name: "Verify sample signature" }).click();
  await expect(workbench.getByRole("status")).toHaveText("Signature does not match the sample.");

  await workbench.getByRole("button", { name: "Retry & DLQ Sim" }).click();
  const replay = workbench.getByRole("button", { name: "Replay event" });
  await expect(replay).toBeDisabled();
  for (let step = 0; step < 5; step += 1) await workbench.getByRole("button", { name: "Next attempt" }).click();
  await expect(replay).toBeEnabled();
  await replay.click();
  await expect(workbench.getByText(/Manual replay creates a new event linked to the original/)).toBeVisible();
  for (const anchor of ["quickstart", "send-events", "receive-webhooks", "api-key-scopes", "payload-transformation", "delivery-recovery"]) {
    await expect(page.locator(`#${anchor}`)).toHaveCount(1);
  }
  await expect(page.locator("#legacy")).toHaveCount(0);
  const signingFormula = page.locator('#webhook-security pre[aria-label="Legacy signing formula"]');
  await expect(signingFormula).toHaveCSS("overflow-x", "auto");
  expect(await signingFormula.evaluate((element) => element.getBoundingClientRect().right)).toBeLessThanOrEqual(390);
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
  expect(externalRequests.filter((url) => /api\.(hookstride\.com|hookstride-dev\.com)/.test(url))).toEqual([]);
});

test("historical benchmark chart changes percentile without changing evidence", async ({ page }) => {
  await page.route("**/*", (route) => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  await page.goto("/docs/performance", { waitUntil: "domcontentloaded" });
  const chart = page.getByRole("region", { name: "Per-project latency distribution" });
  await expect(chart.getByText("171.20 ms", { exact: true }).first()).toBeVisible();
  await chart.getByRole("button", { name: "p50" }).click();
  await expect(chart.getByRole("button", { name: /Project 1 .*13.49 ms/ })).toBeVisible();
  await chart.getByRole("button", { name: /Project 7 .*11.97 ms/ }).click();
  await expect(chart.getByText("Project 7 p99", { exact: true })).toBeVisible();
  await expect(page.getByText("Historical loopback candidate", { exact: false })).toBeVisible();
  await expect(page.getByRole("table")).toContainText("234.53");
});

test("source docs navigation and reference facets preserve endpoint deep links", async ({ page }) => {
  await page.route("**/*", (route) => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/docs", { waitUntil: "domcontentloaded" });
  await expect(page.locator(".docs-redesign")).toHaveAttribute("data-theme", "dark");
  const primary = await page.locator("main > section[id]").evaluateAll(nodes => nodes.map(node => node.id));
  expect(primary).toEqual(["overview", "interactive-workbench", "concepts", "event-use-cases", "quickstart", "cli-console", "language-sdks", "authentication", "provider-credentials", "inbound-routing", "webhook-security", "send-events", "receive-webhooks", "delivery-recovery", "credit-metering", "reference", "errors"]);
  await expect(page.locator("#concepts h3").filter({ hasText: /^(Your backend|Hookstride|Receiver)$/ })).toHaveCount(3);
  await expect(page.locator("#language-sdks .docs-sdk-card")).toHaveCount(8);
  await expect(page.locator("#api-key-scopes tbody tr")).toHaveCount(13);
  await expect(page.locator("main details:not([data-endpoint-card])")).toHaveCount(0);
  const guides = page.getByRole("navigation", { name: "Documentation sections" });
  await expect(guides.getByRole("link", { name: "Authentication & API key scopes", exact: true })).toHaveAttribute("href", "/docs#authentication");
  await expect(guides.getByRole("link", { name: "Authentication", exact: true })).toHaveCount(0);
  await expect(guides.getByRole("link", { name: "API key scopes", exact: true })).toHaveCount(0);

  const hero = page.locator("#overview");
  await expect(hero.getByRole("heading", { level: 1 })).toContainText("Accounted for.");
  await expect(hero.getByRole("link", { name: "API Reference" })).toHaveAttribute("href", "/docs/reference");
  const auth = page.getByRole("group", { name: "Credential type" });
  await auth.getByRole("button", { name: "Control token" }).click();
  const search = page.getByRole("searchbox", { name: "Search API endpoints" });
  await search.fill("no-matching-endpoint-xyz");
  await expect(page.locator("#endpoint-count")).toHaveText("0 endpoints");
  const eventId = "endpoint-post-api-v2-events";
  await page.locator(".nav-endpoint[href='#" + eventId + "']").click();
  await expect(page.locator("#" + eventId)).toHaveJSProperty("open", true);
  await expect(search).toHaveValue("");
  await expect(auth.getByRole("button", { name: "All" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText("Envelope preview", { exact: true })).toHaveCount(0);

  await page.setViewportSize({ width: 390, height: 844 });
  const open = page.getByRole("button", { name: "Open documentation menu" });
  await open.click();
  const nav = page.getByRole("navigation", { name: "Documentation sections" });
  await nav.getByRole("link", { name: "Quickstart" }).click();
  await expect(page).toHaveURL(/#quickstart$/);
  await expect(page.locator("#guide-quickstart-curl")).toBeVisible();
  await expect(page.locator("#quickstart")).toContainText("An event ID in the API response means Hookstride accepted");
  await expect(open).toHaveAttribute("aria-expanded", "false");
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
});


test("light theme canonical code examples retain readable dark foreground", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/docs");
  await expect(page.locator(".docs-redesign")).toHaveAttribute("data-theme", "light");
  await expect(page.locator(".guide-code").first()).toHaveCSS("color", "rgb(23, 37, 50)");
  await expect(page.locator(".guide-code").first()).toHaveCSS("background-color", "rgb(240, 238, 235)");
  await page.goto("/docs/reference");
  await page.locator(".endpoint-card").first().locator("summary").click();
  await expect(page.locator(".snippet-preview").first()).toHaveCSS("color", "rgb(23, 37, 50)");
});


test("dark docs match the supplied canvas, chip, and workbench geometry at screenshot dimensions", async ({ page }) => {
  await page.route("**/*", (route) => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  await page.emulateMedia({ colorScheme: "dark" });
  await page.setViewportSize({ width: 1361, height: 647 });
  await page.goto("/docs");
  const canvas = page.locator(".docs-redesign");
  const chip = page.locator("#base-url").locator("..");
  const workbench = page.locator("#interactive-workbench");
  await expect(canvas).toHaveAttribute("data-theme", "dark");
  await expect(canvas).toHaveCSS("background-color", "rgb(9, 9, 11)");
  await expect(canvas).toHaveCSS("background-image", "none");
  await expect(chip.getByRole("button")).toHaveCount(0);
  await expect(page.locator("#docs-navigation-sidebar").getByRole("link", { name: "Interactive examples", exact: true })).toHaveCount(0);
  await expect(workbench.getByRole("button", { name: "HMAC Verifier" })).toBeVisible();
  const positions = await page.evaluate(() => {
    const demo = document.getElementById("interactive-workbench")!.getBoundingClientRect();
    const hero = document.getElementById("overview")!.getBoundingClientRect();
    const baseUrl = document.getElementById("base-url")!.parentElement!.getBoundingClientRect();
    return { left: demo.left, top: demo.top, gap: demo.top - hero.bottom, chipHeight: baseUrl.height };
  });
  expect(positions.left).toBeCloseTo(336, 0);
  expect(positions.gap).toBeCloseTo(64, 0);
  expect(positions.chipHeight).toBeLessThan(42);
  expect(positions.top).toBeLessThanOrEqual(501);

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(canvas).toHaveCSS("background-color", "rgb(9, 9, 11)");
  await expect(workbench.getByRole("button", { name: "HMAC Verifier" })).toBeVisible();
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
});

test("credit guide preserves purchased terms and negotiated holds", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  for (const theme of ["light","dark"] as const) {
    await page.emulateMedia({colorScheme:theme});
    await page.setViewportSize({width:320,height:800});
    await page.goto("/docs#credit-metering");
    const guide = page.locator("#credit-metering");
    await expect(guide.getByRole("heading",{name:"Credit metering & delivery continuity"})).toBeVisible();
    await expect(guide).toContainText("existing purchases retain their agreed metering terms");
    await expect(guide.locator("#credit-hold-send-curl")).toContainText("X-Hookstride-Accept-Held-Events: 1");
    await expect(guide.locator("#credit-hold-receipt")).toContainText("held_for_credits");
    await expect(guide.locator("#credit-hold-receipt")).toContainText("credit_hold_expires_at");
    await expect(guide.locator("#credit-hold-overflow")).toContainText("CREDIT_HOLD_BUFFER_FULL");
    await expect(guide.locator("#credit-hold-overflow")).toContainText("Retry-After: 60");
    await expect(guide).toContainText("201");
    await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(322);
  }
});

test("all documentation guide content is readable without expanding in both system themes", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  for (const theme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: theme });
    for (const width of [1366, 320]) {
      await page.setViewportSize({ width, height: 800 });
      await page.goto("/docs#payload-transformation");
      await expect(page.locator(".docs-redesign")).toHaveAttribute("data-theme", theme);
      for (const id of ["event-use-cases", "quickstart", "provider-credentials", "inbound-routing", "send-events", "receive-webhooks", "delivery-recovery"]) {
        await expect(page.locator("#" + id).getByRole("heading", { level: 2 })).toBeVisible();
      }
      for (const id of ["guide-quickstart-curl", "guide-send-python", "guide-receive-django-view", "guide-receive-express", "guide-receive-laravel", "sdk-example-go", "payload-transformation"]) {
        await expect(page.locator("#" + id)).toBeVisible();
      }
      await expect(page.locator("#payload-transformation")).toBeInViewport();
      await expect(page.locator("main details:not([data-endpoint-card])")).toHaveCount(0);
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 2);
      if (width === 320) await page.getByRole("button", { name: "Open documentation menu" }).click();
      const nav = page.getByRole("navigation", { name: "Documentation sections" });
      await nav.getByRole("link", { name: "Authentication & API key scopes" }).click();
      await expect(page).toHaveURL(/#authentication$/);
      await expect(page.getByRole("heading", { name: "Authentication & API key scopes" })).toBeInViewport();
      await page.goto("/docs#api-key-scopes");
      await expect(page.locator("#api-key-scopes")).toBeInViewport();
      await page.goto("/docs#django-receiver-example");
      await expect(page.locator("#django-receiver-example")).toBeInViewport();
    }
  }
});

test("copy buttons stay inside their own code boxes and copy only the selected code", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  for (const theme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: theme });
    for (const width of [1366, 320]) {
      await page.setViewportSize({ width, height: 800 });
      await page.goto("/docs#language-sdks");
      await expect(page.locator(".docs-redesign")).toHaveAttribute("data-theme", theme);
      for (const id of ["guide-cli-install", "sdk-install-go", "sdk-example-go", "guide-receive-django-view", "credit-hold-receipt"]) {
        const source = page.locator("#" + id);
        const box = page.locator(".docs-copy-box").filter({ has: source });
        const button = box.locator("button[data-copy-target]");
        await expect(button).toBeVisible();
        await expect(button).toHaveAttribute("data-copy-target", id);
        const bounds = await box.evaluate(el => {
          const outer = el.getBoundingClientRect();
          const preElement = el.querySelector("pre")!;
          const pre = preElement.getBoundingClientRect();
          const icon = el.querySelector("button")!.getBoundingClientRect();
          const preStyle = getComputedStyle(preElement);
          const boxStyle = getComputedStyle(el);
          const buttonStyle = getComputedStyle(el.querySelector("button")!);
          return {
            inside: icon.top >= outer.top && icon.bottom <= outer.bottom && icon.left >= outer.left && icon.right <= outer.right,
            onRight: icon.left >= pre.right,
            singleSurface: [preStyle.borderTopWidth, preStyle.borderRightWidth, preStyle.borderBottomWidth, preStyle.borderLeftWidth].every(width => width === "0px") &&
              preStyle.borderRadius === "0px" && preStyle.boxShadow === "none" &&
              preStyle.backgroundColor === boxStyle.backgroundColor && buttonStyle.backgroundColor === "rgba(0, 0, 0, 0)",
          };
        });
        expect(bounds).toEqual({ inside: true, onRight: true, singleSurface: true });
        await button.click();
        await expect(button).toHaveAttribute("data-copy-state", "copied");
        expect(await page.evaluate(() => navigator.clipboard.readText())).toBe((await source.textContent())!.trim());
      }
      expect(await page.locator("button[data-copy-target]:not(.docs-copy-box > button), button[data-copy-snippet]:not(.docs-copy-box > button)").count()).toBe(0);
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 2);
      const workbench = page.locator("#interactive-workbench");
      const workbenchCopy = workbench.getByRole("button", { name: "Copy", exact: true });
      await expect(workbenchCopy.locator("..")).toHaveClass(/docs-copy-box-workbench/);
      await workbenchCopy.click();
      await expect(workbench.getByRole("button", { name: "Copied", exact: true })).toBeVisible();
      expect(await page.evaluate(() => navigator.clipboard.readText())).toBe((await workbench.locator("pre code").textContent())!);
      await workbench.getByRole("button", { name: "HMAC Verifier" }).click();
      const signature = workbench.locator(".docs-copy-box-signature");
      await expect(signature.locator("button")).toBeEnabled();
      await signature.locator("button").click();
      expect(await page.evaluate(() => navigator.clipboard.readText())).toMatch(/^v1=[0-9a-f]{64}$/);
      await page.goto("/docs/reference#endpoint-post-api-v2-events");
      const endpoint = page.locator("#endpoint-post-api-v2-events");
      await expect(endpoint).toHaveJSProperty("open", true);
      const body = endpoint.getByRole("button", { name: "Copy request body" });
      await expect(body.locator("..")).toHaveClass(/docs-copy-box/);
      await body.click();
      expect(await page.evaluate(() => navigator.clipboard.readText())).toBe((await endpoint.locator(".json-preview code").first().textContent())!.trim());
      await endpoint.getByRole("button", { name: "Python", exact: true }).click();
      const snippet = endpoint.getByRole("button", { name: "Copy code", exact: true });
      await expect(snippet.locator("..")).toHaveClass(/docs-copy-box/);
      await snippet.click();
      expect(await page.evaluate(() => navigator.clipboard.readText())).toBe((await endpoint.locator('[data-snippet="python"] code').textContent())!.trim());
    }
  }
});

test("reference error guide reflects actual Go v2 admission and retry contracts", async ({ page }) => {
  for (const path of ["/docs#errors", "/docs/reference#errors"]) {
    await page.goto(path);
    const guide = page.locator("#errors");
    await expect(guide.getByRole("row").filter({ hasText: "CREDIT_HOLD_BUFFER_FULL" })).toContainText("Retry-After: 60");
    await expect(guide.getByRole("row").filter({ hasText: "EVENT_QUOTA_EXCEEDED" })).toContainText("429");
    await expect(guide.getByRole("row").filter({ hasText: "REQUEST_UNCONFIRMED" })).toContainText("503");
    await expect(guide.getByRole("row").filter({ hasText: "Request body exceeds" })).toContainText("413");
    await expect(guide).toContainText("EVENT_CREDITS_EXHAUSTED");
    await expect(guide).toContainText("held_for_credits");
    await expect(guide.getByRole("link", { name: "Credit metering & delivery continuity" })).toHaveAttribute("href", "/docs#credit-metering");
  }
});

test("CLI has dedicated documentation, accurate release boundaries, and reusable in-panel copies", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  await page.setViewportSize({ width: 1366, height: 800 });
  await page.goto("/docs#cli-console");
  await expect(page.locator("#cli-console").getByRole("link", { name: /dedicated CLI documentation/ })).toHaveAttribute("href", "/docs/cli");
  await expect(page.locator("#guide-cli-install")).toHaveText("uv tool install hookstride-cli");
  await expect(page.locator("#cli-console")).toContainText("API v1 in production and API v2 in development");
  const guides = page.getByRole("navigation", { name: "Documentation sections" });
  await guides.getByRole("link", { name: "CLI & console", exact: true }).click();
  await expect(page).toHaveURL(/\/docs\/cli$/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Hookstride CLI & interactive console");
  await expect(page.locator("#compatibility")).toContainText("CLI 1.2.0 · Published on PyPI · API v1 & v2");
  await expect(page.locator("#compatibility")).toContainText("Production defaults to API v1; development defaults to API v2");
  await expect(page.locator("#cli-uv-install")).toContainText("uv tool install hookstride-cli");
  await expect(page.locator("#cli-pipx-install")).toContainText("pipx install hookstride-cli");
  await expect(page.locator("#cli-upgrade")).toContainText("uv tool upgrade hookstride-cli");
  await expect(page.locator("#install")).toContainText("pipx upgrade hookstride-cli");
  await expect(page.locator("#install")).toContainText("pip install -U hookstride-cli");
  await expect(page.locator("#install")).toContainText("optionally pin hookstride-cli==1.2.0");
  for (const id of ["#cli-uv-install", "#cli-pipx-install", "#cli-upgrade"]) {
    await expect(page.locator(id)).not.toContainText("==1.2.0");
  }
  await expect(page.locator("#send")).toContainText("64 KiB");
  await expect(page.locator("#send")).toContainText("256 KiB");
  await expect(page.locator("#cli-send-event")).toContainText("--idempotency-key");
  await expect(page.locator("#cli-env-and-project")).toContainText("--env dev --api-version v2 status");
  await expect(page.locator("#v2-development")).toContainText("Production currently uses API v1 by default");
  await expect(page.locator("#v2-development")).toContainText("256 KiB");
  await expect(page.locator("#cli-v2-status")).toContainText("--env dev --api-version v2 --json status");
  await expect(page.locator("#cli-v2-send-event")).toContainText("--idempotency-key");
  await expect(page.locator("#cli-v2-send-event")).toContainText("--env dev --api-version v2");
  await expect(page.locator("#cli-v2-send-event")).not.toContainText("--env production");
  await expect(page.locator("main")).not.toContainText("CLI 2.0.0");
  await expect(page.locator("main")).not.toContainText("hookstride-cli==1.0.0");
  await expect(page.locator("#cli-auth-bash")).toContainText("HOOKSTRIDE_CONTROL_TOKEN");
  await expect(page.locator("#cli-send-event")).toContainText("--wait --timeout 120");
  const nav = page.getByRole("navigation", { name: "On this page" });
  for (const [label, anchor] of [["Installation","install"],["Send & inspect events","send"],["Confirmed actions","actions"],["API v2 in development","v2-development"],["Troubleshooting","troubleshooting"]]) {
    await nav.getByRole("link", { name: label, exact: true }).click();
    await expect(page).toHaveURL(new RegExp("#" + anchor + "$"));
    await expect(page.locator("#" + anchor)).toBeInViewport();
  }
  const copy = page.getByRole("button", { name: "Copy uv installation" });
  await copy.click();
  await expect(copy).toHaveAttribute("data-copy-state", "copied");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe((await page.locator("#cli-uv-install").textContent())!.trim());
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain("uv tool install hookstride-cli");
  expect(await page.evaluate(() => navigator.clipboard.readText())).not.toContain("==1.2.0");
  await expect(page.locator("main details")).toHaveCount(0);
  await expect(page.locator("#troubleshooting").getByRole("link", { name: "Errors & limits" })).toHaveAttribute("href", "/docs/reference#errors");
  await page.locator("#troubleshooting").getByRole("link", { name: "Errors & limits" }).click();
  await expect(page).toHaveURL(/\/docs\/reference#errors$/);
  await expect(page.locator("#errors")).toBeVisible();
});

test("SDK docs cover eight languages with setup, send, verify, and tests in narrow mobile themes", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  const languageIds = ["python", "node", "go", "php", "java", "rust", "cpp", "ruby"];
  for (const theme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: theme });
    await page.setViewportSize({ width: 320, height: 800 });
    await page.goto("/docs#language-sdks");
    await page.locator("#language-sdks").getByRole("link", { name: /Read the dedicated SDK documentation/ }).click();
    await expect(page).toHaveURL(/\/docs\/sdks$/);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Hookstride SDKs");
    await expect(page.locator(".docs-redesign")).toHaveAttribute("data-theme", theme);
    await expect(page.locator("#compatibility")).toContainText("API v2 by default");
    await expect(page.locator("#compatibility")).toContainText("Other trusted HTTPS origins default to v1");
    await expect(page.locator("#compatibility")).toContainText("256 KiB");
    await expect(page.locator("#compatibility")).toContainText("64 KiB");
    await expect(page.locator("#sdk-doc-source-clone")).toContainText("d0ef8bdd759df64b230d42b91c0ecfcdba376b26");
    await expect(page.locator("#sending")).toContainText("held_for_credits");
    await expect(page.locator("#sending")).toContainText("credit_hold_expires_at");
    await expect(page.locator("#sending")).toContainText("same HTTPS origin, API version, idempotency key");
    for (const id of languageIds) {
      const section = page.locator("#sdk-" + id);
      await expect(section.getByRole("heading", { level: 2 })).toBeVisible();
      for (const snippet of ["send", "environment", "verify", "test"]) {
        const code = section.locator("#sdk-doc-" + snippet + "-" + id);
        await expect(code).toBeVisible();
        await expect(code.locator("../..").locator("button")).toBeVisible();
      }
      await expect(section.locator("#sdk-doc-environment-"+id)).toContainText("https://api-dev.hookstride.com");
      await expect(section.getByRole("link", { name: "Source and release-specific README" })).toHaveAttribute("href", new RegExp("/tree/d0ef8bdd759df64b230d42b91c0ecfcdba376b26/sdk/" + id + "$"));
    }
    await expect(page.locator("#sdk-doc-send-node")).toContainText('from "hookstride"');
    await expect(page.locator("#sdk-doc-verify-node")).toContainText('from "hookstride"');
    await expect(page.locator("#sdk-doc-send-go")).toContainText("SendEventReceipt");
    await expect(page.locator("#sdk-doc-install-go-0")).toContainText("go mod edit -replace");
    await expect(page.locator("#sdk-doc-legacy-go")).toContainText("@v0.1.0");
    await expect(page.locator("#sdk-doc-install-java-1")).toContainText("<version>0.2.0</version>");
    await expect(page.locator("#sdk-doc-install-ruby-0")).toContainText("hookstride-0.2.0.gem");
    await expect(page.locator("main")).not.toContainText("@hookstride/node");
    await expect(page.locator("main")).not.toContainText("0.1.0-SNAPSHOT");
    await expect(page.locator("#receiving")).toContainText("not generic Standard Webhooks provider verifiers");
    await expect(page.locator("main details")).toHaveCount(0);
    const menu = page.getByRole("button", { name: "Open documentation menu" });
    await menu.click();
    await page.getByRole("navigation", { name: "On this page" }).getByRole("link", { name: "Go", exact: true }).click();
    await expect(page).toHaveURL(/#sdk-go$/);
    await expect(page.locator("#sdk-go")).toBeInViewport();
    await expect(menu).toHaveAttribute("aria-expanded", "false");
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(322);
  }
});
