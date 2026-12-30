import { expect, test } from "@playwright/test";

test("public provider directory preserves reference and supported setup distinctions", async ({page}) => {
 await page.goto("/integrations");
 await expect(page.getByRole("heading", {level:1})).toHaveText("Connect the tools you already use.");
 await expect(page.getByText(/reference catalog, not a list/)).toBeVisible();
 for (const name of ["Stripe", "GitHub", "Paystack", "Shopify", "Braintree"]) {
  await page.getByRole("searchbox", {name:"Search integrations"}).fill(name);
  const link=page.getByRole("link", {name:new RegExp(name+" setup guide","i")});
  await expect(link).toBeVisible(); await link.click();
  await expect(page.getByRole("heading", {level:1})).toContainText(name);
  await expect(page.getByText(/not a promise of production provisioning/)).toBeVisible();
  if(name==="Braintree") await expect(page.getByText(/native connection is not confirmed/i)).toBeVisible();
  await page.goto("/integrations");
 }
 for(const width of [375,768,1024,1360]) {
  await page.setViewportSize({width,height:840});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)).toBeLessThanOrEqual(3);
 }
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
    "/api/v1/events/fanout/",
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
  await page.goto("/integrations");
  await expect(
    page.getByText(/optional outbound fan-out endpoint/),
  ).toBeVisible();
});

test("public Shopify setup points to project availability and its generated URL", async ({ page }) => {
  const guidance = [
    ["/", "Check Connections in your project for Shopify availability."],
    ["/integrations", "register the webhook URL Hookstride gives you in Shopify."],
    ["/docs", "Hookstride provides the webhook URL to register with Shopify."],
    ["/how-it-works", "Connections in your project to see whether Shopify is available."],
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
  const routing = page.getByRole("region", { name: "Routing and delivery formats" });
  for (const [heading, link, operation] of [
    ["Atomic outbound fan-out", /Fan-out API/, "endpoint-post-api-v1-events-fanout"],
    ["Destination authentication", /Inspect delivery settings/, "endpoint-get-api-v1-destinations-id-delivery"],
  ] as const) {
    await expect(routing.getByRole("heading", { name: heading })).toBeVisible();
    await expect(routing.getByRole("link", { name: link })).toHaveAttribute("href", "/docs/reference#" + operation);
  }
  await page.goto("/docs/reference");
  await expect(page.locator("#endpoint-post-api-v1-events-fanout")).toHaveCount(1);
  await expect(page.locator("#endpoint-get-api-v1-destinations-id-delivery")).toHaveCount(1);
});
