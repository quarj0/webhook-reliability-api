import { expect, test } from "@playwright/test";
import { googleRedirectUri } from "../../src/lib/google-redirect";

test(
  "production Google callback uses existing canonical site origin",
  { tag: "@device-independent" },
  () => {
    expect(
      googleRedirectUri({
        siteOrigin: "https://hookstride.com",
        requestUrl: "https://www.hookstride.com/api/auth/google/start",
      }),
    ).toBe("https://hookstride.com/api/auth/google/callback");
  },
);

test(
  "dev Worker Google callback stays isolated from production",
  { tag: "@device-independent" },
  () => {
    expect(
      googleRedirectUri({
        siteOrigin: "https://hookstride-dev.quarjoba.workers.dev",
        requestUrl:
          "https://hookstride-dev.quarjoba.workers.dev/api/auth/google/start",
      }),
    ).toBe(
      "https://hookstride-dev.quarjoba.workers.dev/api/auth/google/callback",
    );
  },
);

test(
  "local development permits explicit callback and request-origin fallback",
  { tag: "@device-independent" },
  () => {
    expect(
      googleRedirectUri({
        explicitUri: "http://localhost:3001/api/auth/google/callback",
        siteOrigin: "https://hookstride.com",
        requestUrl: "http://localhost:3001/api/auth/google/start",
      }),
    ).toBe("http://localhost:3001/api/auth/google/callback");
    expect(
      googleRedirectUri({
        requestUrl: "http://localhost:3001/api/auth/google/start",
      }),
    ).toBe("http://localhost:3001/api/auth/google/callback");
  },
);
