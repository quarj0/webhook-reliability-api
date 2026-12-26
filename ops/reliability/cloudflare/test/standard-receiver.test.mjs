import assert from "node:assert/strict";
import { createHmac, randomUUID } from "node:crypto";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { convertV4MiniflareOptions, Miniflare } from "miniflare";
import { PROBE_TYPE, verifyDelivery } from "../receiver-verification.mjs";
import { verifyStandardDelivery } from "../standard-receiver-verification.mjs";

const key = Buffer.alloc(32, 19);
const secret = "whsec_" + key.toString("base64");
const token = "standard-receiver-receipt-token-fixture-only-123456789";
const encoder = new TextEncoder();

function signed({ scenario = "success", stamp = Math.floor(Date.now() / 1000), probe = "a".repeat(32), id = randomUUID(), synthetic = true } = {}) {
  const body = JSON.stringify({ id, type: PROBE_TYPE, data: { probe_id: probe, synthetic, scenario } });
  const sig = createHmac("sha256", key).update(id + "." + stamp + "." + body).digest("base64");
  const headers = { "Content-Type": "application/json", "Webhook-Id": id,
    "Webhook-Timestamp": String(stamp), "Webhook-Signature": "v1," + sig };
  return { body, headers, id, probe };
}

test("Standard verifier authenticates exact raw bytes, signed ID, multiple signatures and synthetic scope", async () => {
  const input = signed();
  const bytes = encoder.encode(input.body);
  assert.ok(await verifyStandardDelivery(secret, new Headers(input.headers), bytes));
  assert.equal(await verifyDelivery(secret, new Headers(input.headers), bytes), null);
  assert.equal(await verifyStandardDelivery(secret.slice(6), new Headers(input.headers), bytes), null);
  assert.equal(await verifyStandardDelivery(secret, new Headers(input.headers), encoder.encode(input.body + " ")), null);
  assert.equal(await verifyStandardDelivery(secret, new Headers({...input.headers,"Webhook-Id":randomUUID()}), bytes), null);
  const stale = signed({stamp: Math.floor(Date.now()/1000)-301});
  assert.equal(await verifyStandardDelivery(secret, new Headers(stale.headers), encoder.encode(stale.body)), null);
  const wrong = createHmac("sha256", Buffer.alloc(32, 1)).update("wrong payload").digest("base64");
  const multiple = new Headers({...input.headers,"Webhook-Signature":"v1,"+wrong+" "+input.headers["Webhook-Signature"]});
  assert.ok(await verifyStandardDelivery(secret,multiple,bytes));
  for (const field of ["Webhook-Id","Webhook-Timestamp","Webhook-Signature"]) {
    const duplicate = new Headers(input.headers);
    duplicate.append(field,duplicate.get(field));
    assert.equal(await verifyStandardDelivery(secret,duplicate,bytes),null);
  }
  const nonsynthetic = signed({synthetic:false});
  assert.equal(await verifyStandardDelivery(secret, new Headers(nonsynthetic.headers), encoder.encode(nonsynthetic.body)),null);
});

test("isolated Standard worker records only verified synthetic receipts and stable retried IDs", async () => {
  const runtime = new Miniflare(convertV4MiniflareOptions({
    name: "standard-test-receiver",
    modules: ["standard-receiver-worker.mjs","standard-receiver-verification.mjs","receiver-worker.mjs","receiver-verification.mjs"].map(name => ({
      type: "ESModule", path: fileURLToPath(new URL("../" + name, import.meta.url)),
    })),
    compatibilityDate: "2026-11-10",
    durableObjects: { RECEIVER: { className: "SyntheticReceiver", useSQLite: true } },
    bindings: { STANDARD_SIGNING_SECRET: secret, RECEIPT_TOKEN: token },
  }));
  try {
    const worker = await runtime.getWorker();
    const receipt = probe => worker.fetch("https://receiver.example/receipts/"+probe,{headers:{Authorization:"Bearer "+token}});
    const initial = signed({scenario:"retry_once"});
    assert.equal((await worker.fetch("https://receiver.example/hookstride",{method:"POST",body:initial.body+" ",headers:initial.headers})).status,401);
    assert.equal((await receipt(initial.probe)).status,404);
    assert.equal((await worker.fetch("https://receiver.example/hookstride",{method:"POST",...initial})).status,503);
    assert.equal((await receipt(initial.probe)).status,404);
    const retry = signed({scenario:"retry_once",id:initial.id,probe:initial.probe,stamp:Number(initial.headers["Webhook-Timestamp"])+1});
    assert.equal((await worker.fetch("https://receiver.example/hookstride",{method:"POST",...retry})).status,200);
    const stored = await (await receipt(initial.probe)).json();
    assert.deepEqual(stored,{received:true,event_id:initial.id,verified:true,attempts:2});
    assert.equal((await worker.fetch("https://receiver.example/summary")).status,401);
    assert.equal((await worker.fetch("https://receiver.example/receipts/"+initial.probe)).status,401);
    const collision = signed({probe:initial.probe});
    assert.equal((await worker.fetch("https://receiver.example/hookstride",{method:"POST",...collision})).status,409);
  } finally { await runtime.dispose(); }
});
