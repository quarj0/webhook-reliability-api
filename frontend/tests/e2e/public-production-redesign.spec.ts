import { expect, test } from "@playwright/test";
const productionCatalog = {
  schema_version: 1, currency: "GHS", free: { monthly_event_quota: 1000 },
  flex: { amount_minor: 3000, credits_per_purchase: 10000 },
  team: { amount_minor: 9900, monthly_event_quota: 100000, period_days: 30 },
};
for (const colorScheme of ["dark", "light"] as const) {
  test(`public production pages and truthful catalog (${colorScheme})`, async ({ page, request }) => {
    test.setTimeout(90_000);
    await page.emulateMedia({ colorScheme });
    await page.route("**/api/public-billing-catalog", route => route.fulfill({ json: productionCatalog }));
    await page.route("**/*", route => new URL(route.request().url()).hostname === "127.0.0.1" ? route.fallback() : route.abort());
    for (const path of ["/", "/pricing", "/integrations", "/integrations/stripe", "/changelog", "/docs/cli", "/docs/sdks"]) {
      const result = await page.goto(path);
      expect(result?.status()).toBe(200);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      const canonical = page.locator('link[rel="canonical"]');
      await expect(canonical).toHaveCount(1);
      expect(new URL((await canonical.getAttribute("href"))!).href).toBe(new URL(path,"https://hookstride.com").href);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 2)).toBe(true);
    }
    await page.goto("/pricing");
    await expect(page.getByText("1,000", { exact: false }).first()).toBeVisible();
    await expect(page.getByText("10,000", { exact: false }).first()).toBeVisible();
    await expect(page.getByText("100,000", { exact: false }).first()).toBeVisible();
    await expect(page.getByText("Current public catalog.", { exact: false })).toBeVisible();
    await expect(page.getByText("250,000", { exact: false })).toHaveCount(0);
    const sitemap = await (await request.get("/sitemap.xml")).text();
    for (const path of ["/pricing", "/integrations/stripe", "/docs/cli", "/docs/sdks", "/changelog"]) expect(sitemap).toContain(`https://hookstride.com${path}</loc>`);
    expect(sitemap).not.toContain("https://hookstride.com/dashboard");
    const robots = await (await request.get("/robots.txt")).text();
    expect(robots).toContain("Disallow: /dashboard");
  });
}
test("missing catalog never fabricates prices or advances payment", async ({page}) => {
  let writes = 0;
  await page.route("**/api/**", route => {
    if (route.request().method() !== "GET") writes++;
    return route.fulfill({ status: 503, json: { detail: "Unavailable" } });
  });
  await page.goto("/pricing");
  await expect(page.getByText("Current pricing could not be verified.", {exact:false})).toBeVisible();
  await expect(page.getByRole("region", {name:"Pricing estimator unavailable"})).toBeVisible();
  await expect(page.getByText("250,000", {exact:false})).toHaveCount(0);
  expect(writes).toBe(0);
});
