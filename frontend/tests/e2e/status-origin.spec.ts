import { expect, test } from "@playwright/test";
import {
  publicStatusFetchOptions,
  publicStatusUrlForHostname,
  resolvePublicStatusTarget,
} from "../../src/lib/status-origin";

const DEV = "https://hookstride-dev.quarjoba.workers.dev";
const DEV_API = "https://api-dev.hookstride.com";

test("public status fetch options support Cloudflare Workers without following redirects", () => {
  const signal = AbortSignal.timeout(4_000);
  const options = publicStatusFetchOptions(signal);
  expect(options.redirect).toBe("manual");
  expect(options.cache).toBe("no-store");
  expect(options.signal).toBe(signal);
  expect(new Headers(options.headers).get("Accept")).toBe("application/json");
});

test("public status selects dev backend for the real frontend host", () => {
  expect(publicStatusUrlForHostname("hookstride-dev.quarjoba.workers.dev"))
    .toBe(DEV_API + "/status/");
  expect(resolvePublicStatusTarget({
    requestHostname: "hookstride-dev.quarjoba.workers.dev",
    hostHeader: "hookstride-dev.quarjoba.workers.dev",
  })).toEqual({ url: DEV_API + "/status/", code: "ready" });
});

test("Vinext internal request URL still resolves approved Cloudflare binding", () => {
  expect(resolvePublicStatusTarget({
    requestHostname: "localhost",
    hostHeader: "localhost:3000",
    configuredSiteOrigin: DEV,
    configuredBackendOrigin: DEV_API,
  })).toEqual({ url: DEV_API + "/status/", code: "ready" });
  expect(resolvePublicStatusTarget({
    requestHostname: "localhost",
    hostHeader: "hookstride-dev.quarjoba.workers.dev",
  })).toEqual({ url: DEV_API + "/status/", code: "ready" });
});

test("dev binding accepts only known legacy dev backend, never production", () => {
  expect(resolvePublicStatusTarget({
    requestHostname: "localhost",
    hostHeader: null,
    configuredSiteOrigin: DEV,
    configuredBackendOrigin: "https://api-dev.hookstride.voteeasy.net",
  })).toEqual({
    url: "https://api-dev.hookstride.voteeasy.net/status/",
    code: "ready",
  });

  expect(resolvePublicStatusTarget({
    requestHostname: "localhost",
    hostHeader: null,
    configuredSiteOrigin: DEV,
    configuredBackendOrigin: "https://api.hookstride.com",
  })).toEqual({ url: null, code: "configuration_mismatch" });
});

test("production hosts continue using only the production API", () => {
  for (const host of ["hookstride.com", "www.hookstride.com"]) {
    expect(publicStatusUrlForHostname(host))
      .toBe("https://api.hookstride.com/status/");
    expect(resolvePublicStatusTarget({
      requestHostname: host,
      hostHeader: host,
      configuredSiteOrigin: "https://hookstride.com",
      configuredBackendOrigin: "https://api.hookstride.com",
    })).toEqual({ url: "https://api.hookstride.com/status/", code: "ready" });
  }
});

test("unknown hosts and conflicting environment bindings fail closed", () => {
  for (const hostname of [
    "",
    "preview.hookstride.com",
    "hookstride-dev.quarjoba.workers.dev.attacker.example",
    "api-dev.hookstride.com",
  ]) {
    expect(resolvePublicStatusTarget({
      requestHostname: hostname,
      hostHeader: null,
    })).toEqual({ url: null, code: "unrecognized_site" });
  }

  expect(resolvePublicStatusTarget({
    requestHostname: "hookstride-dev.quarjoba.workers.dev",
    hostHeader: "hookstride-dev.quarjoba.workers.dev",
    configuredSiteOrigin: "https://hookstride.com",
  })).toEqual({ url: null, code: "configuration_mismatch" });

  expect(resolvePublicStatusTarget({
    requestHostname: "localhost",
    hostHeader: "hookstride-dev.quarjoba.workers.dev.attacker.example",
    configuredSiteOrigin: DEV,
  })).toEqual({ url: DEV_API + "/status/", code: "ready" });

  expect(resolvePublicStatusTarget({
    requestHostname: "localhost",
    hostHeader: null,
    configuredSiteOrigin: "https://attacker.example",
  })).toEqual({ url: null, code: "configuration_mismatch" });
});

test("public status returns a versioned, sanitized response", async ({ request }) => {
  const response = await request.get("/api/public-status");
  expect(response.status()).toBe(200);
  expect(response.headers()["x-hookstride-status-route-version"]).toBe("4");
  const result = await response.json() as {
    status: string;
    checked_at: string;
    reason?: string;
  };
  expect(["operational", "degraded", "unavailable"]).toContain(result.status);
  expect(Number.isFinite(Date.parse(result.checked_at))).toBe(true);
  if (result.status === "unavailable") {
    expect([
      "unrecognized_site",
      "configuration_mismatch",
      "backend_request_failed",
      "backend_response_invalid",
      "backend_unexpected_status",
    ]).toContain(result.reason);
  }
  expect(Object.keys(result).sort()).toEqual(
    result.reason ? ["checked_at", "reason", "status"] : ["checked_at", "status"],
  );
});
