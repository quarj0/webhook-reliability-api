import { expect, test } from "@playwright/test";

test("public catalog uses validated metadata and does not claim universal activation", async ({ page }) => {
  await page.route("**/api/public-source-catalog", route => route.fulfill({ json: { sources: [
    { slug: "stripe", display_name: "Stripe", category: "payments", scheme: "hmac_sha256", signature_header: "Stripe-Signature", verified: true },
    { slug: "braintree", display_name: "Braintree", category: "payments", scheme: "provider", signature_header: "", verified: false },
  ] } }));
  await page.goto("/integrations");
  await expect(page.getByRole("heading", { name: "Connect the systems you use." })).toBeVisible();
  await expect(page.getByText(/2 catalog entries.*availability varies/)).toBeVisible();
  const table = page.getByRole("table");
  await expect(table.getByRole("row", { name: /Stripe/ })).toContainText("Stripe-Signature");
  await expect(table.getByRole("row", { name: /Braintree/ })).toContainText("Native verification unavailable");
  await page.getByRole("textbox", { name: /Search provider/ }).fill("Stripe");
  await expect(table.getByRole("row", { name: /Braintree/ })).toHaveCount(0);
  await expect(page.getByRole("link", { name: /Provider credential guidance/ })).toHaveAttribute("href", "/docs#provider-credentials");
  await expect(page.getByText(/Connections page to see which providers are enabled/)).toBeVisible();
  for (const width of [375, 768, 1024, 1360]) {
    await page.setViewportSize({ width, height: 840 });
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(3);
  }
});

test("catalog outage leaves accurate examples, not fabricated provider rows", async ({ page }) => {
  await page.route("**/api/public-source-catalog", route => route.fulfill({ status: 503, json: {} }));
  await page.goto("/integrations");
  const table = page.getByRole("table");
  for (const name of [/Stripe/, /GitHub/, /Paystack/, /Shopify/, /Custom HMAC/]) {
    await expect(table.getByRole("row", { name })).toBeVisible();
  }
  await expect(table.getByText(/Legacy X-Paystack-Signature/)).toBeVisible();
  await expect(page.getByText(/Shopify setup is enabled/)).toBeVisible();
  await expect(page.getByText(/sources live in production|connect 2/i)).toHaveCount(0);
});

test("routing and status have discoverable URLs", async ({ request }) => {
  const home = await request.get("/");
  expect(home.status()).toBe(200);
  const sitemap = await request.get("/sitemap.xml");
  expect(sitemap.status()).toBe(200);
  const xml = await sitemap.text();
  expect(xml).not.toContain("https://hookstride.com/status");
  expect(xml).toContain("https://hookstride.com/integrations");
});

test("multi-destination API is documented with truthful event metering", async ({
  page,
}) => {
  await page.goto("/docs");
  await expect(page.getByRole("heading", { name: "Verify Shopify store events" })).toBeVisible();
  await expect(page.getByText("X-Shopify-Hmac-Sha256", { exact: true })).toBeVisible();
  await expect(
    page.getByText("Send to multiple destinations (optional)"),
  ).toBeVisible();
  await expect(page.locator("#guide-send-fanout")).toContainText(
    "/api/v2/events/fanout/",
  );
  await expect(page.locator("#guide-send-fanout")).toContainText(
    "Idempotency-Key",
  );
  await expect(
    page.getByText(/Each recipient gets an independently retried event/),
  ).toBeVisible();
  await expect(
    page.getByText("Example 1: Same event and payload for all destinations"),
  ).toBeVisible();
  await expect(
    page.getByText(
      "Example 2: Different event and payload for each destination",
    ),
  ).toBeVisible();
  await expect(page.locator("#guide-send-fanout-shared")).toContainText(
    '"endpoints"',
  );
  await expect(page.locator("#guide-send-fanout-shared")).toContainText(
    '"booking.confirmed"',
  );
  await expect(page.locator("#guide-send-fanout-shared")).toContainText(
    '"booking_id"',
  );
  await expect(page.locator("#guide-send-fanout")).toContainText(
    '"deliveries"',
  );
  await expect(page.locator("#guide-send-fanout")).toContainText(
    '"device.alert"',
  );
  await expect(page.locator("#guide-send-fanout")).toContainText(
    '"booking.confirmed"',
  );
});

test("public Shopify setup points to project availability and its generated URL", async ({ page }) => {
  const guidance = [
    ["/integrations", "where Shopify setup is enabled."],
    ["/docs", "Hookstride provides the webhook URL to register with Shopify."],
    ["/how-it-works", "Shopify (where enabled in Connections)"],
  ];
  for (const [url, copy] of guidance) {
    await page.goto(url);
    await expect(page.locator("main")).toContainText(copy);
    await expect(page.locator("main")).not.toContainText(
      /Shopify ingress is enabled|Shopify requires enabled ingress|public HTTPS ingress URL for Go staging/i,
    );
  }
});

test("production integration cards point to the documented API operations", async ({ page }) => {
  await page.goto("/integrations");
  await expect(page.getByRole("link", { name: /Provider credential guidance/ })).toHaveAttribute("href", "/docs#provider-credentials");
  const routing = page.getByRole("region", { name: "Routing and delivery formats" });
  await expect(routing.locator('a[href="/docs#payload-transformation"]')).toBeVisible();
  await page.goto("/docs/reference");
  await expect(page.locator("#endpoint-post-api-v2-events-fanout")).toHaveCount(1);
  await expect(page.locator("#endpoint-get-control-v2-projects-project-id-destinations-destination-id-delivery")).toHaveCount(1);
});
