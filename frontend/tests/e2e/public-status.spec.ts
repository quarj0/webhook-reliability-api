import { expect, test } from "@playwright/test";

test(
  "legacy status URL permanently redirects to the official production status page",
  { tag: "@device-independent" },
  async ({ request }) => {
    for (const method of ["GET", "HEAD"]) {
      const result = await request.fetch("/status", {
        method,
        maxRedirects: 0,
      });
      expect(result.status()).toBe(308);
      expect(result.headers()["location"]).toBe(
        "https://status.hookstride.com/",
      );
    }
  },
);

test("public pages link directly to the official status page without polling the retired UI", async ({
  page,
}) => {
  let requests = 0;
  await page.route("**/api/public-status", (route) => {
    requests++;
    return route.abort();
  });
  await page.route("**/api/public-incident-history", (route) => {
    requests++;
    return route.abort();
  });
  await page.goto("/integrations");
  await expect(
    page.getByRole("link", { name: "Service status", exact: true }),
  ).toHaveAttribute("href", "https://status.hookstride.com/");
  await expect(
    page.getByRole("link", { name: /Check service status/ }),
  ).toHaveAttribute("href", "https://status.hookstride.com/");
  expect(requests).toBe(0);
});

test(
  "public status API returns a bounded shape and does not expose dependencies",
  { tag: "@device-independent" },
  async ({ request }) => {
    const result = await request.get("/api/public-status");
    expect(result.status()).toBe(200);
    expect(result.headers()["cache-control"]).toContain("no-store");
    const payload = (await result.json()) as Record<string, unknown>;
    expect(["operational", "degraded", "unavailable"]).toContain(
      payload.status,
    );
    expect(typeof payload.checked_at).toBe("string");
    // A failed probe may include a bounded, non-sensitive diagnostic reason.
    expect(Object.keys(payload).sort()).toEqual(
      payload.reason
        ? ["checked_at", "reason", "status"]
        : ["checked_at", "status"],
    );
    if (payload.reason) {
      expect([
        "unrecognized_site",
        "configuration_mismatch",
        "backend_request_failed",
        "backend_response_invalid",
        "backend_unexpected_status",
      ]).toContain(payload.reason);
    }
    expect(JSON.stringify(payload)).not.toContain("https://api.");
  },
);

test("public footer shows the production status badge on its dark background in both themes", async ({
  page,
}) => {
  await page.route("https://status.hookstride.com/badge?theme=dark", (route) =>
    route.fulfill({ contentType: "text/html", body: "<p>Operational</p>" }),
  );
  await page.goto("/integrations");
  const badge = page.locator(
    'footer iframe[title="Hookstride production status"]',
  );
  await expect(badge).toHaveCount(1);
  await badge.scrollIntoViewIfNeeded();
  await expect(badge).toBeVisible();
  await expect(badge).toHaveAttribute(
    "src",
    "https://status.hookstride.com/badge?theme=dark",
  );
  await expect(badge).toHaveAttribute("loading", "lazy");
  await expect(badge).toHaveAttribute("referrerpolicy", "no-referrer");

  await page.getByRole("button", { name: "Switch to dark mode" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(badge).toHaveAttribute(
    "src",
    "https://status.hookstride.com/badge?theme=dark",
  );

  await page.setViewportSize({ width: 375, height: 812 });
  await badge.scrollIntoViewIfNeeded();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(overflow).toBeLessThanOrEqual(3);
});
