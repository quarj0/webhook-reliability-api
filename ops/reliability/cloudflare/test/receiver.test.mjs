import assert from "node:assert/strict";
import { createHmac, randomUUID } from "node:crypto";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { convertV4MiniflareOptions, Miniflare } from "miniflare";
import { authorized, verifyDelivery, PROBE_TYPE } from "../receiver-verification.mjs";

const secret = "receiver-signing-secret-test-only-1234567890";
const token = "receipt-read-token-test-only-different-1234567890";

function signed({ scenario = "success", stamp = Math.floor(Date.now() / 1000), probe = "a".repeat(32), id = randomUUID() } = {}) {
  const body = JSON.stringify({ id, type: PROBE_TYPE, data: { probe_id: probe, synthetic: true, scenario } });
  const digest = createHmac("sha256", secret).update(stamp + "." + body).digest("hex");
  const headers = { "Content-Type": "application/json", "X-Webhook-Id": id,
    "X-Webhook-Event": PROBE_TYPE, "X-Webhook-Timestamp": String(stamp), "X-Webhook-Signature": "v1=" + digest };
  return { body, headers };
}

test("receiver authenticates raw body, timestamps, header agreement and synthetic scope", async () => {
  const input = signed();
  const bytes = new TextEncoder().encode(input.body);
  assert.ok(await verifyDelivery(secret, new Headers(input.headers), bytes));
  assert.equal(await verifyDelivery(secret, new Headers(input.headers), new TextEncoder().encode(input.body + " ")), null);
  assert.equal(await verifyDelivery(secret, new Headers({ ...input.headers, "X-Webhook-Id": randomUUID() }), bytes), null);
  const stale = signed({ stamp: Math.floor(Date.now() / 1000) - 301 });
  assert.equal(await verifyDelivery(secret, new Headers(stale.headers), new TextEncoder().encode(stale.body)), null);
  assert.equal(await authorized("Bearer " + token, token), true);
  assert.equal(await authorized("Bearer wrong", token), false);
});

test("real receiver verifies before persistence, deduplicates, and simulates bounded retry failures", async () => {
  const runtime = new Miniflare(convertV4MiniflareOptions({
    name: "test-receiver",
    modules: ["receiver-worker.mjs", "receiver-verification.mjs"].map(name => ({
      type: "ESModule", path: fileURLToPath(new URL("../" + name, import.meta.url)),
    })),
    compatibilityDate: "2026-11-10",
    durableObjects: { RECEIVER: { className: "SyntheticReceiver", useSQLite: true } },
    bindings: { SIGNING_SECRET: secret, RECEIPT_TOKEN: token },
  }));
  try {
    const worker = await runtime.getWorker();
    const receipt = probe => worker.fetch("https://receiver.example/receipts/" + probe,
      { headers: { Authorization: "Bearer " + token } });
    const input = signed();
    const invalid = await worker.fetch("https://receiver.example/hookstride", {
      method: "POST", body: input.body + " ", headers: input.headers,
    });
    assert.equal(invalid.status, 401);
    assert.equal((await receipt("a".repeat(32))).status, 404);
    for (let index = 0; index < 2; index++) {
      const accepted = await worker.fetch("https://receiver.example/hookstride", { method: "POST", ...input });
      assert.equal(accepted.status, 200);
    }
    const stored = await (await receipt("a".repeat(32))).json();
    assert.equal(stored.received, true);
    assert.equal(stored.verified, true);
    assert.equal(stored.attempts, 2);
    assert.equal((await worker.fetch("https://receiver.example/receipts/" + "a".repeat(32))).status, 401);
    for (const [scenario, code, probe] of [["retry_once", 503, "b"], ["rate_limit_once", 429, "c"]]) {
      const request = signed({ scenario, probe: probe.repeat(32) });
      const first = await worker.fetch("https://receiver.example/hookstride", { method: "POST", ...request });
      assert.equal(first.status, code);
      assert.equal(first.headers.get("Retry-After"), "2");
      assert.equal((await receipt(probe.repeat(32))).status, 404);
      assert.equal((await worker.fetch("https://receiver.example/hookstride", { method: "POST", ...request })).status, 200);
      assert.equal((await (await receipt(probe.repeat(32))).json()).attempts, 2);
    }
    const permanent = signed({ scenario: "permanent_failure", probe: "d".repeat(32) });
    assert.equal((await worker.fetch("https://receiver.example/hookstride", { method: "POST", ...permanent })).status, 400);
    assert.equal((await receipt("d".repeat(32))).status, 404);
    const collision = signed({ probe: "a".repeat(32) });
    assert.equal((await worker.fetch("https://receiver.example/hookstride", { method: "POST", ...collision })).status, 409);
    assert.equal((await worker.fetch("https://receiver.example/summary")).status, 401);
    const summary = await (await worker.fetch("https://receiver.example/summary", {
      headers: { Authorization: "Bearer " + token },
    })).json();
    assert.equal(summary.verified_receipts, 3);
    assert.equal(summary.verified_attempts, 7);
  } finally { await runtime.dispose(); }
});
