import { expect, test } from "@playwright/test";

const pages = [
  ["/", "Webhook Delivery Platform"],
  ["/how-it-works", "How Hookstride works — Bidirectional webhook delivery & replay"],
  ["/integrations", "Webhook routing and integrations"],
  ["/docs", "Developer documentation"],
  ["/docs/reference", "Webhook API Reference"],
  ["/support", "Contact Hookstride — Developer Support"],
] as const;

test("public pages have distinct search and share metadata", { tag: "@device-independent" }, async ({ page, request }) => {
  const sitemap = await request.get("/sitemap.xml");
  expect(sitemap.ok()).toBeTruthy();
  const xml = await sitemap.text();
  const descriptions = new Set<string>();

  for (const [path, title] of pages) {
    const result = await page.goto(path, { waitUntil: "domcontentloaded" });
    expect(result?.ok()).toBeTruthy();
    const expectedTitle = title.includes("Hookstride") ? title : title + " — Hookstride";
    await expect(page).toHaveTitle(expectedTitle);
    const canonical = page.locator('link[rel="canonical"]');
    await expect(canonical).toHaveCount(1);
    expect(new URL((await canonical.getAttribute("href"))!).href).toBe(
      new URL(path, "https://hookstride.com").href,
    );
    expect(xml).toContain(`<loc>${new URL(path, "https://hookstride.com").href}</loc>`);

    const description = page.locator('meta[name="description"]');
    await expect(description).toHaveCount(1);
    const content = await description.getAttribute("content");
    expect(content?.trim()).toBeTruthy();
    descriptions.add(content!);
    await expect(page.locator('meta[property="og:title"]')).toHaveAttribute(
      "content",
      expectedTitle,
    );
    await expect(page.locator('meta[property="og:image"]')).toHaveAttribute(
      "content",
      "https://hookstride.com/images/hookstride-social.png",
    );
  }
  expect(descriptions.size).toBe(pages.length);
  expect(xml).not.toContain("<loc>https://hookstride.com/dashboard");
  expect(xml).not.toContain("<loc>https://hookstride.com/login");
});

test("home and docs explain the product without requiring sign-in", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText(/Webhook infrastructure/i);
  await expect(page.getByRole("link", { name: "Explore docs" })).toHaveAttribute("href", "/docs");
  await page.goto("/docs");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(/^Every event\.\s*Accounted for\.$/);
});
