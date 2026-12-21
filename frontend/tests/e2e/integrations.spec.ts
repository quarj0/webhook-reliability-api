import { expect, test } from "@playwright/test";

test("public integration guide accurately presents available providers and limits", async ({
  page,
}) => {
  await page.goto("/integrations");
  await expect(
    page.getByRole("heading", { name: "Webhook integrations and event routing" }),
  ).toBeVisible();

  const providerTable = page.getByRole("table");
  await expect(providerTable.getByRole("row", { name: /Shopify/ })).toContainText("HMAC-SHA256 (Base64)");
  for (const name of ["Stripe", "GitHub", "Paystack", "Shopify", "Custom HMAC"]) {
    await expect(providerTable.getByRole("rowheader", { name })).toBeVisible();
  }
  await expect(
    providerTable.getByRole("row", { name: /Paystack/ }),
  ).toContainText("whsec_");
  await expect(
    providerTable.getByRole("row", { name: /Paystack/ }),
  ).toContainText("Legacy");
  await expect(
    page.getByRole("heading", { name: "Route a provider's webhooks" }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: /Configure incoming routing/ }),
  ).toHaveAttribute("href", "/docs#inbound-routing");
  await expect(
    page.getByText(
      /verified events to one or more destinations using the routing options supported by that source/i,
    ),
  ).toBeVisible();
  await expect(
    providerTable.getByRole("row", { name: /Custom HMAC/ }),
  ).toContainText("Timestamped HMAC-SHA256");
  await expect(
    page.getByText(/Connect your own applications and services using Custom HMAC/i),
  ).toBeVisible();
  await expect(
    page.getByText(/unsupported signature format, verify their events in your application/i),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: /Incoming signature verification/ }),
  ).toBeVisible();
  const routing = page.getByRole("region", { name: "Routing and delivery formats" });
  await expect(routing.getByText(/Field maps use JSON fields and fixed values rather than scripts/i)).toBeVisible();
  await expect(routing.getByText(/outgoing signature is separate from the upstream provider['’]s signature/i)).toBeVisible();
  await expect(page.getByText(/Multiple matching rules/)).toBeVisible();
  await expect(
    page.getByRole("link", { name: /Request an integration/ }),
  ).toHaveAttribute("href", "/support");

  for (const width of [375, 768, 1024, 1360]) {
    await page.setViewportSize({ width, height: 840 });
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(
      overflow,
      "integrations guide overflow at " + width,
    ).toBeLessThanOrEqual(3);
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
    ["Atomic outbound fan-out", /Fan-out API/, "endpoint-post-api-v2-events-fanout"],
    ["Destination authentication", /Inspect delivery settings/, "endpoint-get-control-v2-projects-project-id-destinations-destination-id-delivery"],
  ] as const) {
    await expect(routing.getByRole("heading", { name: heading })).toBeVisible();
    await expect(routing.getByRole("link", { name: link })).toHaveAttribute("href", "/docs/reference#" + operation);
  }
  await page.goto("/docs/reference");
  await expect(page.locator("#endpoint-post-api-v2-events-fanout")).toHaveCount(1);
  await expect(page.locator("#endpoint-get-control-v2-projects-project-id-destinations-destination-id-delivery")).toHaveCount(1);
});
