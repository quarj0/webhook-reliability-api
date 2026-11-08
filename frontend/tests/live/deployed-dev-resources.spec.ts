import { randomUUID } from "node:crypto";

import { expect, test } from "@playwright/test";

// Live dev checks deliberately use random nonexistent IDs and no credentials,
// so they cannot change, charge, or inspect a real user's workspace.
const api =
  process.env.HOOKSTRIDE_LIVE_BACKEND_URL ?? "https://api-dev.hookstride.com";
const web =
  process.env.HOOKSTRIDE_LIVE_FRONTEND_URL ??
  "https://hookstride-dev.quarjoba.workers.dev";

test.describe("deployed billing, destination, ingress and activity security", () => {
  test("billing overview and paid checkout require authenticated owner", async ({
    request,
  }) => {
    const base = api + "/control/v1/projects/" + randomUUID() + "/billing/";
    const overview = await request.get(base);
    expect(overview.status()).toBe(401);
    const checkout = await request.post(base + "checkout/", {
      data: { plan_code: "team" },
    });
    expect(checkout.status()).toBe(401);
    const verify = await request.post(base + "verify/", {
      data: { reference: "whr_missing_checkout_01234567890123456" },
    });
    expect(verify.status()).toBe(401);
  });

  test("Paystack callback refuses unsigned notifications", async ({
    request,
  }) => {
    const response = await request.post(api + "/billing/webhooks/paystack/", {
      headers: { "Content-Type": "application/json" },
      data: { event: "charge.success", data: { reference: "qa-unsigned" } },
      timeout: 25_000,
    });
    expect(
      response.status(),
      "Missing Paystack signature must be rejected",
    ).toBe(401);
  });

  test("destination configuration requires authentication", async ({
    request,
  }) => {
    const base =
      api + "/control/v1/projects/" + randomUUID() + "/destinations/";
    expect((await request.get(base)).status()).toBe(401);
    expect(
      (
        await request.post(base, {
          data: { name: "Not allowed", url: "https://example.com/webhook" },
        })
      ).status(),
    ).toBe(401);
    expect(
      (await request.get(base + randomUUID() + "/delivery/")).status(),
    ).toBe(401);
  });

  test("incoming source, route, binding and registration management is private", async ({
    request,
  }) => {
    const base = api + "/control/v1/projects/" + randomUUID() + "/incoming/";
    for (const suffix of [
      "sources/",
      "routes/",
      "bindings/",
      "registration-keys/",
    ]) {
      const response = await request.get(base + suffix);
      expect(response.status(), "GET " + suffix).toBe(401);
    }
    const create = await request.post(base + "sources/", {
      data: { name: "Not allowed", provider: "custom", routing: "rules" },
    });
    expect(create.status()).toBe(401);
  });

  test("nonexistent incoming receiver cannot accept a fabricated event", async ({
    request,
  }) => {
    const sourceId = randomUUID();
    const response = await request.post(api + "/ingest/v1/" + sourceId + "/", {
      headers: { "Content-Type": "application/json" },
      data: { id: randomUUID(), type: "qa.missing_source" },
      timeout: 25_000,
    });
    expect(response.status(), "Unknown source must not accept an event").toBe(
      404,
    );
  });

  test("event logs, details and CSV/JSON exports require authentication", async ({
    request,
  }) => {
    const base = api + "/control/v1/projects/" + randomUUID() + "/";
    for (const path of [
      "events/",
      "events/" + randomUUID() + "/",
      "events/export/?export_type=csv",
      "events/export/?export_type=json",
      "delivery-stats/",
    ]) {
      const response = await request.get(base + path);
      expect(response.status(), "GET " + path).toBe(401);
      expect(
        response.headers()["content-disposition"],
        "Unauthenticated activity export must not download a file",
      ).toBeUndefined();
    }
  });

  test("frontend billing, destination, incoming and activity routes require sign-in", async ({
    page,
  }) => {
    const projectId = randomUUID();
    for (const route of ["billing", "destinations", "incoming", "events"]) {
      await page.goto(web + "/dashboard/projects/" + projectId + "/" + route);
      await expect(page, "Unauthenticated access to " + route).toHaveURL(
        /\/login(?:\?|$)/,
      );
    }
  });
});
