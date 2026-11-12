import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { convertV4MiniflareOptions, Miniflare } from "miniflare";

const project = randomUUID();
const destination = randomUUID();
const token = "runner-token-for-local-tests-only-1234567890";
const apiKey = "whrk_local_test_only_do_not_use";
const receiptToken = "receipt-token-for-local-tests-only-1234567890";

test("capacity runner authenticates, bounds work, checks project, verifies receipts and reuses evidence", async () => {
  let posts = 0;
  let mismatch = false;
  const receipts = new Map();
  const submitted = [];
  const runtime = new Miniflare(convertV4MiniflareOptions({
    name: "test-capacity",
    modules: ["capacity-worker.mjs", "receiver-verification.mjs", "probe.mjs"].map(name => ({
      type: "ESModule", path: fileURLToPath(new URL("../" + name, import.meta.url)),
    })),
    compatibilityDate: "2026-11-10",
    durableObjects: { BATCHES: { className: "CapacityBatch", useSQLite: true },
      RATE_GATES: { className: "CapacityRateGate", useSQLite: true } },
    bindings: { RUNNER_TOKEN: token, API_ORIGIN: "https://api-dev.hookstride.com",
      RECEIVER_ORIGIN: "https://receiver.example", TEST_PROJECT_ID: project, DESTINATION_ID: destination },
    outboundService: async request => {
      const url = new URL(request.url);
      if (url.hostname === "api-dev.hookstride.com") {
        assert.equal(request.headers.get("Authorization"), "Bearer " + apiKey);
        if (url.pathname === "/api/v1/project/") return Response.json({ id: mismatch ? randomUUID() : project });
        assert.equal(url.pathname, "/api/v1/events/");
        const event = await request.json();
        assert.equal(event.endpoint, destination);
        posts++;
        submitted.push(Date.now());
        const id = randomUUID();
        receipts.set(event.payload.probe_id, id);
        return Response.json({ id }, { status: 201 });
      }
      assert.equal(url.hostname, "receiver.example");
      assert.equal(request.headers.get("Authorization"), "Bearer " + receiptToken);
      const id = receipts.get(url.pathname.split("/").pop());
      return Response.json({ received: true, verified: true, event_id: id });
    },
  }));
  try {
    const worker = await runtime.getWorker();
    const input = { run_id: randomUUID(), total: 2, rate: 50, api_key: apiKey, receipt_token: receiptToken };
    const run = (body = input, auth = token) => worker.fetch("https://runner.example/run", {
      method: "POST", headers: { Authorization: "Bearer " + auth, "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    assert.equal((await run(input, "wrong")).status, 401);
    assert.equal((await run({ ...input, total: 501 })).status, 400);
    assert.equal((await run({ ...input, total: 100, rate: 1 })).status, 400);
    assert.equal(posts, 0);
    mismatch = true;
    assert.equal((await run()).status, 409);
    assert.equal(posts, 0);
    mismatch = false;
    const response = await run();
    assert.equal(response.status, 200);
    const result = await response.json();
    assert.equal(result.receipts_verified, 2);
    assert.equal(result.accepted_confirmed, 2);
    assert.equal(result.unknown_or_unconfirmed, 0);
    assert.ok(result.elapsed_seconds_including_drain > 0);
    const repeated = await (await run()).json();
    assert.equal(repeated.receipts_verified, 2);
    assert.equal(repeated.elapsed_seconds_including_drain, result.elapsed_seconds_including_drain);
    assert.equal(posts, 2);
    assert.equal((await run({ ...input, total: 3 })).status, 409);
    assert.equal(posts, 2);
    assert.equal(JSON.stringify(result).includes(apiKey), false);
    assert.equal(JSON.stringify(result).includes(receiptToken), false);
    // Invoke two delayed batches directly: all their absolute deadlines are
    // past, but actual submissions must still share one paced grant stream.
    const bindings = await runtime.getBindings();
    const delayed = { ...input, run_id: randomUUID(), total: 12, rate: 20, started_at: Date.now() - 5000 };
    submitted.length = 0;
    const batches = [0, 10].map(offset => bindings.BATCHES.get(bindings.BATCHES.idFromName(delayed.run_id + ":" + offset))
      .fetch("https://batch.internal/run", { method: "POST", body: JSON.stringify({ ...delayed, offset }) }));
    await Promise.all(batches);
    assert.equal(submitted.length, 12);
    assert.ok(submitted.at(-1) - submitted[0] >= 450, "late batches must not catch up in a burst");
  } finally { await runtime.dispose(); }
});
