import { expect, test } from "@playwright/test";

test("the internal performance report is not published in production", async ({ request }) => {
  const response = await request.get("/docs/performance");
  expect(response.status()).toBe(404);

  const sitemap = await request.get("/sitemap.xml");
  expect(sitemap.ok()).toBe(true);
  const sitemapXml = await sitemap.text();
  expect(sitemapXml).toContain("<loc>https://hookstride.com/docs</loc>");
  expect(sitemapXml).not.toContain("/docs/performance");
});
