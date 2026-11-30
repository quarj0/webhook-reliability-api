import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import ts from "typescript";

const source = readFileSync(new URL("../../src/lib/dashboard-read-retry.ts", import.meta.url), "utf8");
const js = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 } }).outputText;
const { retryDashboardRead } = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));

test("recovers from a gateway response and connection interruption", async () => {
  let calls = 0;
  const delays = [];
  const result = await retryDashboardRead(async (signal) => {
    assert.equal(signal.aborted, false);
    if (++calls === 1) return new Response(null, { status: 502 });
    if (calls === 2) throw new TypeError("connection interrupted");
    return new Response("ok");
  }, async (ms) => { delays.push(ms); }, () => 0);
  assert.equal(await result.text(), "ok");
  assert.equal(calls, 3);
  assert.deepEqual(delays, [250, 750]);
});

test("never retries authentication, authorization, rate limits or other responses", async () => {
  for (const status of [400, 401, 403, 404, 429, 500]) {
    let calls = 0;
    const response = await retryDashboardRead(async () => {
      calls++;
      return new Response(null, { status });
    }, async () => assert.fail("unexpected retry"));
    assert.equal(response.status, status);
    assert.equal(calls, 1);
  }
});

test("stops after three temporary failures without inventing successful data", async () => {
  let calls = 0;
  const response = await retryDashboardRead(async () => {
    calls++;
    return new Response(null, { status: 503 });
  }, async () => {});
  assert.equal(response.status, 503);
  assert.equal(calls, 3);
  calls = 0;
  await assert.rejects(retryDashboardRead(async () => {
    calls++;
    throw new TypeError("offline");
  }, async () => {}), /offline/);
  assert.equal(calls, 3);
});

test("a simulated deployment burst preserves the retry cap and disperses retries", async () => {
  const sessions = 1000;
  const delays = [];
  let requests = 0;
  await Promise.all(Array.from({ length: sessions }, async (_, id) => {
    let calls = 0;
    const response = await retryDashboardRead(async () => {
      requests++;
      return new Response(null, { status: ++calls < 3 ? 522 : 200 });
    }, async (ms) => { delays.push(ms); }, () => (id % 100) / 100);
    assert.equal(response.status, 200);
    assert.equal(calls, 3);
  }));
  assert.equal(requests, sessions * 3);
  assert.equal(delays.length, sessions * 2);
  assert.ok(new Set(delays).size >= 100);
  assert.ok(delays.every((ms) => ms >= 250 && ms < 1500));
});
