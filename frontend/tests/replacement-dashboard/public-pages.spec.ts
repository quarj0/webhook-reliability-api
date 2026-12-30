import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { createChangelog, developmentSiteOrigin } from "../../src/lib/changelog-policy";

const releasedNotes = JSON.parse(readFileSync(new URL("../../src/data/changelog-released.json", import.meta.url), "utf8"));
const developmentNotes = JSON.parse(readFileSync(new URL("../../src/data/changelog-development.json", import.meta.url), "utf8"));
const changelogForOrigin = createChangelog(releasedNotes, developmentNotes);

// Local test machines may already have a system Chromium. Hosted CI can keep
// the normal Playwright-installed browser.
if (process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE) {
  test.use({
    launchOptions: {
      executablePath: process.env.HOOKSTRIDE_TEST_CHROMIUM_EXECUTABLE,
    },
  });
}

const publicRoutes = [
  "/", "/pricing", "/how-it-works", "/integrations", "/docs", "/docs/reference",
  "/docs/performance", "/docs/cli", "/docs/sdks", "/security", "/support", "/changelog", "/compare",
  "/compare/build-vs-buy", "/compare/svix", "/compare/hookdeck",
  "/compare/hook0", "/use-cases", "/use-cases/saas-webhooks",
  "/use-cases/incoming-webhooks", "/use-cases/booking-order-payment-events",
  "/tools", "/tools/webhook-signature-generator", "/tools/webhook-signature-verifier",
  "/tools/webhook-payload-validator", "/tools/webhook-retry-calculator",
  "/tools/idempotency-key-generator", "/guides/at-least-once-delivery-and-idempotency",
  "/terms", "/privacy", "/billing-policy", "/acceptable-use", "/cookies",
  "/data-processing", "/subprocessors", "/security-policy",
];

test("public pages survive the homepage and navigation update", async ({ request }) => {
  for (const path of publicRoutes) {
    const response = await request.get(path);
    expect(response.status(), path).toBe(200);
  }
  const sitemap = await (await request.get("/sitemap.xml")).text();
  expect(sitemap.match(/https:\/\/hookstride\.com\/compare\/hook0</g)).toHaveLength(1);
  for (const path of publicRoutes) {
    expect(sitemap, path).toContain("https://hookstride.com" + path + "<");
  }
});

test("source homepage direct navigation and docs remain reachable", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  await page.setViewportSize({width:1366,height:768});
  await page.goto("/",{waitUntil:"domcontentloaded"});
  await expect(page.getByRole("heading",{level:1})).toContainText("for both directions");
  await expect(page.locator('pre[aria-label="Webhook code example"]')).toContainText("https://api-dev.hookstride.com/api/v2/events/");
  await expect(page.locator('pre[aria-label="Webhook code example"]')).toContainText("$HOOKSTRIDE_DEV_API_KEY");
  await page.getByRole("button",{name:"Hookstride CLI",exact:true}).click();
  await expect(page.locator('pre[aria-label="Webhook code example"]')).toContainText("uv tool install hookstride-cli");
  await expect(page.locator('pre[aria-label="Webhook code example"]')).not.toContainText("==1.2.0");
  await expect(page.locator('pre[aria-label="Webhook code example"]')).toContainText("--idempotency-key order-1042-paid");
  await expect(page.locator('pre[aria-label="Webhook code example"]')).not.toContainText("hookstride listen");
  const footer=page.getByRole("navigation",{name:"Footer navigation"});
  await expect(footer.getByRole("link",{name:"Security model",exact:true})).toHaveCount(0);
  await expect(footer.getByRole("link",{name:"Developer tools",exact:true})).toHaveAttribute("href","/tools");
  await expect(footer.getByRole("link",{name:"Privacy Policy",exact:true})).toHaveAttribute("href","/privacy");
  await expect(footer.getByRole("link",{name:"Changelog",exact:true})).toHaveAttribute("href","/changelog");
  const flow=page.locator("#lifecycle");
  await expect(flow.getByRole("button",{name:/Accepted/})).toBeVisible();
  await flow.getByRole("button",{name:/Retrying/}).click();
  await expect(flow.getByRole("heading",{name:"Smart Backoff & Retry-After",exact:true})).toBeVisible();
  await expect(page.locator("#pricing")).toBeVisible();
  const nav=page.getByRole("navigation",{name:"Main navigation"});
  for(const [name,href] of [["How it works","/how-it-works"],["Integrations","/integrations"],["Pricing","/#pricing"],["Docs","/docs"],["Compare","/compare"]]) {
    await expect(nav.getByRole("link",{name,exact:true})).toHaveAttribute("href",href);
  }
  await nav.getByRole("link",{name:"Docs",exact:true}).click();
  await expect(page).toHaveURL(/\/docs$/);
  const scopes = page.locator("#api-key-scopes");
  await expect(scopes).toContainText("Available permissions are shown when creating a project API key.");
  await expect(scopes).toContainText("limited to their issuing project");
  await expect(scopes.getByRole("columnheader")).toHaveText(["Scope", "Display name"]);
  await expect(scopes.locator("tbody tr")).toHaveCount(13);
  await expect(scopes.getByRole("row", { name: /events:read/ })).toContainText("Read events and delivery history");
  await expect(scopes.getByRole("row", { name: /events:write/ })).toContainText("Send webhook events");
  await expect(scopes.getByText(/Requires backend support|Catalog only|Not enabled/i)).toHaveCount(0);
  await page.goto("/docs/reference",{waitUntil:"domcontentloaded"});
  await expect(page.locator("#endpoint-search")).toBeVisible();
});

test("source homepage fits mobile and follows both system themes", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  await page.setViewportSize({width:390,height:844});
  await page.emulateMedia({reducedMotion:"reduce",colorScheme:"dark"});
  await page.goto("/",{waitUntil:"domcontentloaded"});
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
  await expect(page.getByRole("link",{name:"Explore docs"})).toBeVisible();
  await expect(page.getByRole("link",{name:/Open full pricing/})).toBeVisible();
  await expect(page.locator(".public-shell")).toHaveCSS("background-color","rgb(9, 9, 11)");
  await page.emulateMedia({colorScheme:"light"});
  await expect(page.locator("html")).toHaveAttribute("data-theme","light");
  await expect(page.locator(".public-shell")).toHaveCSS("background-color","rgb(247, 246, 244)");
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
});

test("API reference uses canonical v2 paths and control-token configuration snippets", async ({ page }) => {
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    return url.hostname === "127.0.0.1" ? route.continue() : route.abort();
  });
  await page.goto("/docs/reference", { waitUntil: "domcontentloaded" });
  await expect(page.locator("#legacy")).toHaveCount(0);
  await expect(page.locator("[data-endpoint-card] summary").filter({ hasText: /\/(api|control|ingest)\/v1\// })).toHaveCount(0);
  const delivery = page.locator("#endpoint-post-control-v2-projects-project-id-destinations-destination-id-delivery");
  await delivery.locator("summary").click();
  await expect(delivery.locator(".auth-badge")).toHaveText("Control token");
  await expect(delivery.locator('[data-snippet="curl"]')).toContainText("$HOOKSTRIDE_CONTROL_TOKEN");
  await expect(delivery.locator('[data-snippet="curl"]')).toContainText("/control/v2/projects/{project_id}/destinations/{destination_id}/delivery/");
  const event = page.locator("#endpoint-post-api-v2-events");
  await event.locator("summary").click();
  await expect(event.locator(".auth-badge")).toHaveText("Project key");
  await page.goto("/docs#inbound-routing", { waitUntil: "domcontentloaded" });
  const reference = page.getByRole("link", { name: "Register a trusted reference →", exact: true });
  await expect(reference).toHaveAttribute("href", "#endpoint-post-control-v2-projects-project-id-incoming-bindings");
  await expect(page.locator("#endpoint-post-control-v2-projects-project-id-incoming-bindings")).toHaveCount(1);
});

test("reference registration now documents scoped credentials and rotation/deletion", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  await page.goto("/docs/reference");
  await expect(page.locator("#endpoint-count")).toHaveText("66 endpoints");
  const authFilter = page.getByRole("group", {name:"Credential type"});
  await authFilter.getByRole("button", {name:"Registration key"}).click();
  await expect(page.locator("#endpoint-count")).toHaveText("1 endpoint");
  const registration = page.locator("#endpoint-post-control-v2-incoming-register-reference");
  await registration.locator("summary").click();
  await expect(registration.locator(".auth-badge")).toHaveText("Registration key");
  await expect(registration.locator('[data-snippet="curl"]')).toContainText("$HOOKSTRIDE_REGISTRATION_KEY");
  await expect(registration.locator('[data-snippet="curl"]')).not.toContainText("HOOKSTRIDE_CONTROL_TOKEN");
  for (const [label,lang] of [["JavaScript","javascript"],["Python","python"]]) {
    await registration.getByRole("button",{name:label,exact:true}).click();
    await expect(registration.locator(`[data-snippet="${lang}"]`)).toContainText("YOUR_REGISTRATION_KEY");
    await expect(registration.locator(`[data-snippet="${lang}"]`)).not.toContainText("YOUR_CONTROL_TOKEN");
  }
  await authFilter.getByRole("button",{name:"All"}).click();
  for (const id of ["endpoint-delete-control-v2-projects-project-id-incoming-bindings-binding-id","endpoint-post-control-v2-projects-project-id-incoming-registration-keys-key-id-rotate"]) {
    const card = page.locator("#"+id);
    await card.locator("summary").click();
    await expect(card.locator(".auth-badge")).toHaveText("Control token");
  }
});

test("system-only appearance and notice have truthful copy and non-overlapping controls", async ({ page }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  await page.addInitScript(() => { localStorage.setItem("webhook-docs-theme", "dark"); });
  await page.emulateMedia({colorScheme:"light"});
  for (const width of [1366, 800, 390]) {
    await page.setViewportSize({width,height:800});
    await page.goto("/");
    await expect(page.locator("html")).toHaveAttribute("data-theme","light");
    const notice=page.getByRole("complementary",{name:"Cookie information"});
    await expect(notice).toContainText("notice acknowledgement");
    await expect(notice).not.toContainText("display preference");
    const button=notice.getByRole("button",{name:"Got it"});
    await button.scrollIntoViewIfNeeded();
    const got=await button.boundingBox(),support=await page.getByRole("button",{name:"Open Hookstride Support"}).boundingBox();
    expect(got).not.toBeNull();expect(support).not.toBeNull();
    expect(got!.x+got!.width<=support!.x || got!.y+got!.height<=support!.y || support!.y+support!.height<=got!.y).toBe(true);
  }
  await page.goto("/cookies");
  await expect(page.getByText(/does not save a separate theme preference/i)).toBeVisible();
});

test("shared public and documentation footers expose working destinations, without overflow", async ({ page, request }) => {
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  const targets = new Set<string>();
  for (const [width,theme] of [[320,"light"],[390,"dark"],[1366,"light"],[1366,"dark"]] as const) {
    await page.emulateMedia({colorScheme:theme});
    await page.setViewportSize({width,height:800});
    for (const path of ["/","/docs/cli","/pricing","/support"]) {
      await page.goto(path);
      const footer = page.getByRole("navigation",{name:"Footer navigation"});
      await expect(footer).toBeVisible();
      for (const title of ["Product","Tools & references","Learn","Resources","Legal & compliance"]) {
        await expect(footer.getByRole("heading",{name:title,exact:true})).toBeVisible();
      }
      const links = await footer.getByRole("link").evaluateAll(nodes=>nodes.map(node=>node.getAttribute("href") ?? ""));
      for (const href of links) if (href.startsWith("/")) targets.add(href);
      await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width+2);
    }
  }
  for (const href of targets) {
    const response = await request.get(href);
    expect(response.ok(),href).toBeTruthy();
    if (href.includes("#")) {
      const [route,anchor] = href.split("#");
      await page.goto(route);
      await expect(page.locator("#"+anchor),href).toHaveCount(1);
    }
  }
});

test("changelog publishes only curated release entries and verifies development isolation", async ({ request, page }) => {
  const production = changelogForOrigin("https://hookstride.com");
  const preview = changelogForOrigin(developmentSiteOrigin);
  expect(production.development).toEqual([]);
  expect(changelogForOrigin().development).toEqual([]);
  expect(changelogForOrigin("https://untrusted.example").development).toEqual([]);
  expect(preview.released).toEqual(production.released);
  // Preview may be empty after all verified releases have been promoted.
  const previewFixture = { ...production.released[0], id: "2099-01-01-preview", date: "2099-01-01" };
  expect(createChangelog([], [previewFixture])(developmentSiteOrigin).development).toHaveLength(1);
  expect(createChangelog([], [previewFixture])("https://hookstride.com").development).toEqual([]);
  const firstNote = releasedNotes[0];
  expect(() => createChangelog([firstNote, firstNote], [])).toThrow(/unique/);
  expect(() => createChangelog([firstNote], [firstNote])).toThrow(/unique/);
  expect(() => createChangelog([firstNote, { ...firstNote, id: '2099-01-01-future', date: '2099-01-01' }], [])).toThrow(/newest-first/);
  expect(() => createChangelog([{ ...firstNote, links: [{ label: 'Unsafe', href: '//example.org' }] }], [])).toThrow(/public site/);
  expect(() => createChangelog([{ ...firstNote, links: [{ label: 'Private', href: '/dashboard' }] }], [])).toThrow(/public site/);

  const ids = [...preview.released, ...preview.development].map(entry => entry.id);
  expect(new Set(ids).size).toBe(ids.length);
  const now = new Date().toISOString().slice(0, 10);
  for (const entries of [preview.released, preview.development]) {
    const dates = entries.map(entry => entry.date);
    expect(dates).toEqual([...dates].sort().reverse());
    for (const date of dates) expect(date <= now, date).toBeTruthy();
  }

  // Every changelog target must still exist on the release target. Check
  // same-site routes and real fragment IDs without contacting third parties.
  const hrefs = new Set([...preview.released, ...preview.development].flatMap(entry => entry.links.map(link => link.href)));
  for (const href of hrefs) {
    const [pathname, fragment] = href.split("#");
    const response = await request.get(pathname);
    expect(response.status(), href).toBe(200);
    if (fragment) expect(await response.text(), href).toContain('id="' + fragment + '"');
  }

  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  await page.goto("/");
  await page.getByRole("navigation", { name: "Footer navigation" }).getByRole("link", { name: "Changelog", exact: true }).click();
  await expect(page).toHaveURL(/\/changelog$/);
  await expect(page).toHaveTitle(/Changelog/);
  await expect(page.locator('link[rel="canonical"]')).toHaveAttribute("href", "https://hookstride.com/changelog");
  const expected = changelogForOrigin(process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN);
  const releasedSection = page.getByRole("region", { name: "Released updates" });
  await expect(releasedSection.locator("article")).toHaveCount(expected.released.length);
  await expect(releasedSection.locator("article h3")).toHaveText(expected.released.map(entry => entry.title));
  expect(await releasedSection.locator("time").evaluateAll(times => times.map(time => time.getAttribute("datetime"))))
    .toEqual(expected.released.map(entry => entry.date));

  const previewSection = page.getByRole("region", { name: "Preview updates" });
  if (expected.development.length) {
    await expect(previewSection).toContainText("not released to production");
    await expect(previewSection.locator("article h3")).toHaveText(expected.development.map(entry => entry.title));
  } else {
    await expect(previewSection).toHaveCount(0);
  }

  const first = expected.released[0];
  const permalink = releasedSection.getByRole("link", { name: "Permalink to " + first.title });
  await permalink.focus();
  await expect(permalink).toBeFocused();
  await page.keyboard.press("Enter");
  await expect.poll(() => new URL(page.url()).hash).toBe("#" + first.id);
  await expect(releasedSection.locator("article").first()).toHaveAttribute("id", first.id);
  await expect(releasedSection.locator("article").first()).toBeVisible();
});

const payloadBillingCopy = /(?:per\s+started\s+64\s*KiB|credits?\s+per\s+64\s*KiB|\b[1-4](?:\s*[–—-]\s*[1-4])?\s+credits?\s*\/\s*payload|payload[ -]credit calculation|payload-based credit terms|sized by uncompressed payload|larger events? may use more than one credit|uncompressed payload size|uses six credits)/i;

test("all public pages keep payload-size credit calculations exclusively in Billing Policy", async ({ request, page }) => {
  test.setTimeout(180_000);
  await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.continue() : route.abort());
  const sitemap = await (await request.get("/sitemap.xml")).text();
  const discovered = [...sitemap.matchAll(/<loc>(https:\/\/hookstride\.com[^<]*)<\/loc>/g)]
    .map(match => new URL(match[1]).pathname);
  const paths = [...new Set([...publicRoutes, ...discovered, "/billing", "/login"])].filter(path => path !== "/billing-policy");
  expect(paths.filter(path => path.startsWith("/integrations/")).length).toBeGreaterThanOrEqual(100);
  const status = await request.get("/status",{maxRedirects:0});
  expect(status.status()).toBe(308);
  expect(status.headers()["location"]).toBe("https://status.hookstride.com/");
  // Audit every tracked sitemap route, including every provider guide,
  // without taking a screenshot or exercising any external service.
  for (let i=0;i<paths.length;i+=8) {
    const group = paths.slice(i,i+8);
    const html = await Promise.all(group.map(async path=>{
      const response = await request.get(path);
      expect(response.status(),path).toBe(200);
      return response.text();
    }));
    const copy = await page.evaluate(pages=>pages.map(markup=>{
      const doc = new DOMParser().parseFromString(markup,"text/html");
      doc.querySelectorAll("script,style,template,noscript").forEach(el=>el.remove());
      const walker = doc.createTreeWalker(doc.body,NodeFilter.SHOW_TEXT);
      const text = [];
      while(walker.nextNode())text.push(walker.currentNode.textContent || "");
      return [doc.title,doc.querySelector('meta[name="description"]')?.getAttribute("content"),...text].join(" ").replace(/\s+/g," ");
    }),html);
    copy.forEach((value,index)=>expect(value,group[index]).not.toMatch(payloadBillingCopy));
  }
});

test("simplified public copy links to the detailed policy in both system themes", async ({ page }) => {
  await page.route("**/*", route=>new URL(route.request().url()).hostname==="127.0.0.1"?route.continue():route.abort());
  for (const [scheme,width] of [["dark",1366],["light",320]] as const) {
    await page.emulateMedia({colorScheme:scheme});
    await page.setViewportSize({width,height:800});
    for (const path of ["/","/pricing","/billing","/compare","/docs#credit-metering","/terms"]) {
      await page.goto(path);
      const main=page.getByRole("main");
      await expect(main.locator('a[href="/billing-policy"]').first()).toBeVisible();
      expect(await main.innerText(),path).not.toMatch(payloadBillingCopy);
      await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width+2);
    }
    await page.goto("/billing-policy");
    const policy=page.getByRole("main");
    await expect(policy).toContainText("For purchases under payload-based credit terms");
    await expect(policy).toContainText("1 credit per started 64 KiB");
    await expect(policy).toContainText("Older event-based purchases retain their original metering terms");
    await expect(policy).toContainText("larger events may use more than one credit");
    await expect(policy).toContainText("Lossless storage compression does not reduce the billed byte length");
    await expect(policy).toContainText("destinations uses six credits");
    for(const band of ["0–64 KiB","Over 64–128 KiB","Over 128–192 KiB","Over 192–256 KiB"])
      await expect(policy.getByText(band,{exact:true})).toBeVisible();
    await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width+2);
    await page.goto("/docs/cli");
    await expect(page.getByRole("main")).toContainText("64 KiB with API v1 or 256 KiB with API v2");
    await page.goto("/docs#credit-metering");
    await expect(page.locator("#send-events")).toContainText("256 KiB per destination");
    await expect(page.locator("#credit-hold-send-curl")).toContainText("X-Hookstride-Accept-Held-Events: 1");
  }
});

test("public marketing does not promise uncommissioned credit holds", async ({ page }) => {
  for (const path of ["/", "/pricing", "/billing"]) {
    await page.goto(path);
    await expect(page.getByText(/credit exhaustion protection for up to|24.hour credit hold buffers|up to 24h credit buffer|bounded credit buffering \(up to 24h\)/i)).toHaveCount(0);
  }
});
