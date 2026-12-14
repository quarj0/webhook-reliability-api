import { expect, test } from "@playwright/test";

import { guidanceForDelivery } from "../../src/lib/delivery-diagnostics";

test("delivery diagnostics map common receiver errors without exposing secrets", () => {
  const cases = [
    [401, "authentication"],
    [403, "authentication"],
    [404, "path not found"],
    [429, "rate limiting"],
    [504, "timed out"],
    [503, "server error"],
    [302, "redirect"],
    [422, "rejected the event"],
    [409, "conflict"],
  ] as const;
  for (const [code, expected] of cases) {
    const hint = guidanceForDelivery("failed", code, false);
    expect(hint.title.toLowerCase(), String(code)).toContain(expected);
    expect(hint.detail).toContain("duplicate event IDs");
    expect(JSON.stringify(hint)).not.toContain("Bearer");
    expect(JSON.stringify(hint)).not.toContain("whrk_");
  }
  const network = guidanceForDelivery("failed", null, false);
  expect(network.detail).toContain("TLS");
});

test("delivery diagnostics distinguish queued and scheduled retries", () => {
  expect(guidanceForDelivery("pending", null, false).title).toBe("Queued");
  expect(guidanceForDelivery("delivering", null, false).title).toBe(
    "Delivery in progress",
  );
  expect(guidanceForDelivery("delivered", 200, false).title).toBe("Delivered");
  const scheduled = guidanceForDelivery("failed", 503, true);
  expect(scheduled.detail).toContain("further attempt is scheduled");
  expect(scheduled.detail).not.toContain("manual replay");
});
