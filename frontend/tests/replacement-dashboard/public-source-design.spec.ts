import { createHash, createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
const providerCatalog = JSON.parse(readFileSync(path.join(process.cwd(), "src/data/public-provider-catalog.json"), "utf8")) as Array<{slug: string}>;
const providerBrands = JSON.parse(readFileSync(path.join(process.cwd(), "src/data/provider-brands.json"), "utf8")) as Record<string, {file: string}>;
import { expect, test } from "@playwright/test";

test("provider-first catalog stays searchable during API outages and links to technical guidance", async ({ page, request }) => {
  await page.route("**/api/public-source-catalog", route => route.fulfill({ status: 503, json: {} }));
  await page.goto("/integrations");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Connect the tools");
  await expect(page.getByRole("main").getByRole("status")).toContainText("of 102 providers");
  const cards = page.getByRole("list", { name: "Webhook providers" });
  await expect(cards.getByRole("link")).toHaveCount(24);
  await expect(cards.locator("img").first()).toBeVisible();
  const logo = cards.locator("img").first();
  await expect.poll(() => logo.evaluate((element: HTMLImageElement) => element.complete && element.naturalWidth > 0)).toBeTruthy();
  await expect(page.getByRole("columnheader", { name: "Signature Header" })).toHaveCount(0);
  await page.getByRole("button", { name: "Next", exact: true }).click();
  await expect(page.getByRole("main").getByRole("status")).toContainText("25–48");
  await page.getByRole("button", { name: "Payments", exact: true }).click();
  await expect(cards.getByRole("link", { name: "Stripe setup guide" })).toBeVisible();
  await page.getByRole("searchbox", { name: "Search integrations" }).fill("Stripe");
  await expect(cards.getByRole("link")).toHaveCount(1);
  const stripe = cards.getByRole("link", { name: "Stripe setup guide" });
  await expect(stripe).toHaveAttribute("href", "/integrations/stripe");
  await stripe.click();
  await expect(page.getByRole("heading", { level: 1, name: "Stripe Webhook Integration" })).toBeVisible();
  await expect(page.getByText("Stripe-Signature", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: /Provider credential guidance/ })).toHaveAttribute("href", "/docs#provider-credentials");
  await expect(page.getByRole("link", { name: "All integrations" })).toHaveAttribute("href", "/integrations");
  for (const provider of ["paystack", "airtable", "gitbucket", "braintree", "standard_webhooks", "custom"]) {
    const response = await request.get("/integrations/" + provider);
    expect(response.ok(), provider).toBeTruthy();
  }
  await page.goto("/integrations/braintree");
  await expect(page.getByText("Native verification unavailable", { exact: true })).toBeVisible();
  await page.goto("/integrations/paystack");
  await expect(page.getByText(/Prefer the endpoint’s/)).toContainText("whsec_");
  await expect(page.getByText(/Prefer the endpoint’s/)).toContainText("sk_");
  expect((await request.get("/integrations/not-a-real-provider")).status()).toBe(404);
});

test("provider directory uses only local logo assets, handles valid live catalog updates and fits both themes", async ({ page }) => {
  await page.route("**/api/public-source-catalog", route => route.fulfill({ status: 200, json: { sources: [
    {slug:"github",display_name:"GitHub",category:"developer",scheme:"hmac_body",signature_header:"X-Hub-Signature-256",verified:true},
    {slug:"new_provider",display_name:"New Catalog Provider",category:"platform",scheme:"hmac_body",signature_header:"X-Provider-Check",verified:false},
    {slug:"constructor",display_name:"Constructor Source",category:"constructor",scheme:"hmac_body",signature_header:"",verified:false},
  ] } }));
  for (const theme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: theme });
    await page.setViewportSize({ width: 320, height: 800 });
    await page.goto("/integrations");
    await expect(page.getByRole("main").getByRole("status")).toContainText("of 3 providers");
    await expect(page.getByRole("link", { name: "GitHub setup guide" }).locator("img")).toHaveAttribute("src", /^\/provider-logos\//);
    await expect(page.getByRole("link", { name: "New Catalog Provider setup guide" }).locator('[data-provider-logo="unbranded"]')).toHaveCount(1);
    await expect(page.getByRole("link", {name:"Constructor Source setup guide"})).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(322);
    await page.getByRole("searchbox", { name: "Search integrations" }).fill("notfound");
    await expect(page.getByRole("button", { name: "Reset filters" })).toBeVisible();
    await page.getByRole("button", { name: "Reset filters" }).click();
    await expect(page.getByRole("main").getByRole("status")).toContainText("of 3 providers");
  }
});

test("mobile category strip keeps the first provider visible and supports keyboard selection", async ({ page }) => {
  await page.route("**/api/public-source-catalog", route => route.fulfill({ status: 503, json: {} }));
  await page.setViewportSize({width:320,height:800});
  await page.emulateMedia({colorScheme:"light"});
  await page.goto("/integrations");
  const list = page.getByRole("list", {name:"Webhook providers"});
  await expect(list.getByRole("link").first()).toBeInViewport();
  const group = page.getByRole("group", {name:"Provider categories"});
  expect(await group.evaluate(el => el.scrollWidth > el.clientWidth)).toBeTruthy();
  const custom = group.getByRole("button", {name:"Custom",exact:true});
  await custom.focus();
  await expect(custom).toBeFocused();
  await page.keyboard.press("Space");
  await expect(custom).toHaveAttribute("aria-pressed","true");
  await expect(list.getByRole("link")).toHaveCount(1);
  await expect(list.getByRole("link")).toContainText("Custom HMAC");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(322);
});

test("every named bundled provider has a unique, checksum-pinned local brand asset", async ({ request }) => {
  const root = path.join(process.cwd(), "public", "provider-logos");
  const manifest = JSON.parse(readFileSync(path.join(root, "sources.json"), "utf8")).assets as Record<string, {file?: string; sha256?: string; source: string}>;
  const brands = providerBrands as Record<string, {file: string}>;
  const named = providerCatalog.filter(entry => entry.slug !== "custom");
  expect(named).toHaveLength(101);
  expect(Object.keys(brands)).toHaveLength(named.length);
  expect(manifest.custom.file).toBeUndefined();
  const files = new Set<string>();
  const hashes = new Set<string>();
  for (const provider of named) {
    const file = brands[provider.slug].file;
    const source = manifest[provider.slug];
    expect(file, provider.slug).toBe(source.file);
    expect(file).toMatch(/^[a-z0-9_]+\.(svg|png)$/);
    expect(source.source).toMatch(/^https:\/\//);
    const bytes = readFileSync(path.join(root, file));
    const hash = createHash("sha256").update(bytes).digest("hex");
    expect(hash, provider.slug).toBe(source.sha256);
    files.add(file); hashes.add(hash);
  }
  expect(files.size).toBe(named.length);
  expect(hashes.size).toBe(named.length);
  const assets = await Promise.all([...files].map(file => request.get("/provider-logos/" + file)));
  expect(assets.every(response => response.ok())).toBeTruthy();
  const sitemap = await request.get("/sitemap.xml");
  const xml = await sitemap.text();
  for (const provider of providerCatalog) expect(xml).toContain("https://hookstride.com/integrations/" + provider.slug + "</loc>");
});

test("source workbench never verifies a missing or stale digest", async ({ page }) => {
  await page.goto("/tools");
  const secret = "disposable-fixture-only";
  const timestamp = "1766332800";
  const body = "{\"name\":\"O'Reilly\",\"id\":9007199254740993}";
  await page.getByLabel("Signing secret").fill(secret);
  await page.getByLabel("Unix timestamp (seconds)").fill(timestamp);
  await page.getByLabel("Raw JSON body").fill(body);
  await page.getByRole("button", { name: "Compute & compare digest" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("received digest");
  await expect(page.getByText(/MATCH ·/)).toHaveCount(0);
  const digest = createHmac("sha256", secret).update(timestamp + "." + body).digest("hex");
  await page.getByLabel(/Received signature/).fill("v1=" + digest);
  await page.getByRole("button", { name: "Compute & compare digest" }).click();
  await expect(page.getByText(/MATCH · digest matches supplied inputs/)).toBeVisible();
  await page.getByLabel("Raw JSON body").fill(body + " ");
  await expect(page.getByText(/MATCH ·/)).toHaveCount(0);
  await page.getByRole("tab", { name: "Request Builder" }).click();
  const snippet = page.getByRole("main").locator("pre");
  await expect(snippet).toContainText("DESTINATION_UUID");
  await expect(snippet).toContainText("9007199254740993");
  await expect(snippet).toContainText("O'" + String.fromCharCode(92) + "''Reilly");
});

test("published Terms keep the source layout and actual section anchors", async ({ page }) => {
  await page.goto("/terms");
  const terms = page.getByRole("navigation", { name: "Terms sections" });
  await expect(terms.getByRole("link")).toHaveCount(16);
  await terms.getByRole("link", { name: /Plans & billing/ }).click();
  await expect(page).toHaveURL(/#s7$/);
  await expect(page.locator("#s7")).toContainText("Plans, payment and usage measurement");
});
