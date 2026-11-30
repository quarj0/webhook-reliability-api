import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

const m = { exports: {} };
vm.runInNewContext(ts.transpileModule(readFileSync(new URL("../../src/lib/bounded-request-body.ts", import.meta.url), "utf8"), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText, { exports: m.exports, module: m, TextDecoder, Uint8Array, setTimeout, clearTimeout });
const { readBoundedRequestBody } = m.exports;
const encode = (text) => new TextEncoder().encode(text);
const request = (chunks, headers = {}) => new Request("https://example.test/", {
  method: "POST", headers, duplex: "half",
  body: new ReadableStream({ start(controller) {
    for (const chunk of chunks) controller.enqueue(chunk);
    controller.close();
  } }),
});
const status = (expected) => (error) => error.status === expected;

test("enforces actual UTF-8 bytes across chunk boundaries and accepts exact limit", async () => {
  const bytes = encode('{"x":"é"}');
  assert.equal(await readBoundedRequestBody(request([bytes.slice(0, 7), bytes.slice(7)]), bytes.length), '{"x":"é"}');
  await assert.rejects(readBoundedRequestBody(request([bytes]), bytes.length - 1), status(413));
  await assert.rejects(readBoundedRequestBody(request([bytes], { "content-length": "1" }), bytes.length - 1), status(413));
  await assert.rejects(readBoundedRequestBody(request([encode("a")], { "content-length": "999999" }), 4096), status(413));
});

test("rejects invalid UTF-8 and absent body", async () => {
  await assert.rejects(readBoundedRequestBody(request([new Uint8Array([0xc3])]), 4096), status(400));
  await assert.rejects(readBoundedRequestBody(new Request("https://example.test/"), 4096), status(400));
});

test("cancels oversized or stalled streams without waiting for cancellation", async () => {
  for (const oversized of [true, false]) {
    let cancelled = false;
    const body = new ReadableStream({
      start(controller) { if (oversized) controller.enqueue(new Uint8Array(4097)); },
      cancel() { cancelled = true; return new Promise(() => {}); },
    });
    const req = new Request("https://example.test/", { method: "POST", body, duplex: "half" });
    await assert.rejects(readBoundedRequestBody(req, 4096, 25), status(oversized ? 413 : 408));
    assert.equal(cancelled, true);
    assert.equal(body.locked, false);
  }
});

test("1,000 mixed exact-limit, fragmented and oversized requests", async () => {
  const bytes = encode("a".repeat(256));
  for (let i = 0; i < 1000; i++) {
    const split = i % 255 + 1;
    const req = request([bytes.slice(0, split), bytes.slice(split)]);
    if (i % 2) await assert.rejects(readBoundedRequestBody(req, 255), status(413));
    else assert.equal((await readBoundedRequestBody(req, 256)).length, 256);
  }
});
