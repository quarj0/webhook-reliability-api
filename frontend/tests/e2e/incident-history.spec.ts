import { expect, test } from "@playwright/test";

test(
  "legacy independent monitoring API remains available with a bounded response",
  { tag: "@device-independent" },
  async ({ request }) => {
    const response = await request.get("/api/public-incident-history");
    expect(response.status()).toBe(200);
    const payload = await response.json();
    expect(typeof payload.available).toBe("boolean");
    expect(Object.keys(payload).sort()).toEqual([
      "available",
      "checked_at",
      "incidents",
      "services",
    ]);
    expect(Array.isArray(payload.incidents)).toBe(true);
    if (!payload.available) {
      expect(payload.checked_at).toBeNull();
      expect(payload.services).toEqual({});
      expect(payload.incidents).toEqual([]);
    }
  },
);
