import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const require = createRequire(import.meta.url);
function load(path, overrides = {}, fetcher = fetch) {
  const source = readFileSync(new URL(path, import.meta.url), "utf8");
  const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
  const m = { exports: {} };
  vm.runInNewContext(compiled, { exports: m.exports, module: m, require: name => overrides[name] || require(name), AbortController, AbortSignal, setTimeout, clearTimeout, fetch: fetcher });
  return m.exports;
}
const shared = load("../../src/lib/bounded-backend-read.ts");
const deps = { "@/lib/bounded-backend-read": shared };
const { parseEventPage, parseEventDetail, attemptBatch, replayRejection } = load("../../src/lib/activity-read.ts", deps);
const row = n => ({ id: "00000000-0000-0000-0000-" + String(n).padStart(12, "0"), event_type: "test.event", destination_name: "Receiver", status: "delivered", attempt_count: 1, created_at: "2026-11-29T00:00:00Z", delivered_at: null });
const page = results => ({ count: 1_000_000, next: "ignored", previous: null, results });
test("large history uses bounded page and attempt batches", () => {
  const rows = Array.from({length:100}, (_, i) => row(i));
  assert.equal(parseEventPage(page(rows)).results.length, 100);
  for (let i = 0; i < 5; i++) {
    assert.equal(attemptBatch(rows, i).length, 20);
    assert.equal(attemptBatch(rows, i)[0].id, row(i * 20).id);
  }
  assert.equal(attemptBatch(rows, 5).length, 0);
  assert.equal(parseEventPage(page([...rows, row(100)])), null);
  assert.equal(parseEventPage(page([row(1),row(1)])), null);
  assert.equal(parseEventPage({...page(rows),count:1}), null);
});
test("malformed page and mismatched event detail are unavailable", () => {
  for (const v of [null, {}, page([{...row(1), id:"other"}]), page([{...row(1), status:"unknown"}])]) assert.equal(parseEventPage(v),null);
  assert.equal(parseEventDetail({...row(1), attempts:[]},row(2).id),null);
  assert.equal(parseEventDetail({...row(1), attempts:[]},row(1).id).id,row(1).id);
});
test("manual and live reads cannot get stuck on stalled headers or bodies", async () => {
  for (const fetcher of [() => new Promise(() => {}), async () => ({ok:true,status:200,headers:new Headers(),json:()=>new Promise(()=>{})})]) {
    const {readActivity} = load("../../src/lib/activity-read.ts",deps,fetcher);
    assert.equal(await readActivity("/test",parseEventPage,new AbortController().signal,15),null);
  }
});
test("superseded reads never return a snapshot", async () => {
  const controller = new AbortController();
  const {readActivity} = load("../../src/lib/activity-read.ts",deps,async () => {
    controller.abort();
    return Response.json(page([row(1)]));
  });
  assert.equal(await readActivity("/test",parseEventPage,controller.signal,1000),null);
});

test("definitive replay rejection retains quota feedback but transport failures remain ambiguous", async () => {
  for (const [status, code, detail] of [
    [402, "EVENT_CREDITS_EXHAUSTED", "Purchase credits first."],
    [429, "EVENT_QUOTA_EXCEEDED", "Monthly quota exceeded."],
  ]) {
    const response = await shared.boundedBackendRead(async () => Response.json({code, detail}, {status}), r => r.json(), 1000, true);
    assert.equal(response.ok, false);
    assert.equal(replayRejection(response.status, response.data), detail);
    const defaultRead = await shared.boundedBackendRead(async () => Response.json({code, detail}, {status}), r => r.json(), 1000);
    assert.equal(defaultRead.data, null);
  }
  assert.match(replayRejection(403, null), /Replay rejected/);
  for (const status of [200, 408, 500, 502, 503, 504]) assert.equal(replayRejection(status, { detail: "unknown" }), null);
  const form = readFileSync(new URL("../../src/components/replay-button.tsx", import.meta.url), "utf8");
  assert.match(form, /replayRejection\(response.status, data\)/);
  assert.match(form, /toast.error\(rejection\);\s*return;/);
});


test("mixed funded and held/expired receipts remain available without permitting unknown or contradictory state", () => {
  const hold = { ...row(2), status: "held_for_credits", attempt_count: 0, credit_hold_expires_at: "2026-12-22T00:00:00Z" };
  const expired = { ...hold, id: row(3).id, status: "expired_for_credits" };
  const rows = [row(1), hold, expired];
  assert.equal(parseEventPage(page(rows)).results.length, 3);
  for (const event of [hold, expired]) {
    assert.equal(parseEventDetail({ ...event, attempts: [] }, event.id).credit_hold_expires_at, hold.credit_hold_expires_at);
    assert.equal(parseEventDetail({ ...event, attempts: [{ attempt_number: 1, created_at: hold.created_at }] }, event.id), null);
    for (const bad of [
      {...event, credit_hold_expires_at: undefined},
      {...event, credit_hold_expires_at: "invalid"},
      {...event, attempt_count: 1},
      {...event, delivered_at: event.created_at},
    ]) assert.equal(parseEventPage(page([row(1), bad])), null);
  }
  const {guidanceForDelivery} = load("../../src/lib/delivery-diagnostics.ts");
  assert.equal(guidanceForDelivery(hold.status, null, false).title, "Held for credits");
  assert.match(guidanceForDelivery(expired.status, null, false).detail, /without delivery or charge/);
  assert.equal(parseEventPage(page([{...hold, status:"arbitrary_future_status"}])), null);
});

test("activity export retains the exact same-origin scoped path and encoded filters", () => {
  const {activityExportHref} = load("../../src/lib/activity-export-link.ts");
  const project = row(1).id;
  const filters = { q: 'javascript:alert(1)&export_type=evil#fragment', endpoint: '//evil.example/path', export_type: "invalid" };
  for (const kind of ["csv", "json"]) {
    const href = activityExportHref(project, filters, kind);
    const url = new URL(href, "https://site.test");
    assert.equal(url.origin, "https://site.test");
    assert.equal(url.pathname, "/api/projects/" + project + "/events/export");
    assert.equal(url.searchParams.get("q"), filters.q);
    assert.equal(url.searchParams.get("endpoint"), filters.endpoint);
    assert.deepEqual(url.searchParams.getAll("export_type"), [kind]);
    assert.equal(url.hash, "");
  }
  for (const invalid of ["..", "//evil.example", "javascript:alert(1)", "../another", "%2f%2f"]) {
    assert.equal(activityExportHref(invalid, filters, "csv"), undefined);
  }
});

test("support contact accepts bounded valid emails and rejects malformed dot-heavy inputs without backend calls", async () => {
  let calls = 0;
  const {POST} = load("../../src/app/api/support/route.ts", {
    "next/server": { NextResponse: Response },
    "@/lib/session": { validRequestOrigin: request => request.headers.get("origin") === "https://site.test" },
    "@/lib/backend": { djangoFetch: async () => { calls++; return Response.json({ok:true}); }, readResponse: response => response.json() },
  });
  const send = (email, origin = "https://site.test") => POST(new Request("https://site.test/api/support", {
    method: "POST", headers: {"origin":origin,"content-type":"application/json"},
    body: JSON.stringify({ name:"Synthetic QA", email, message:"A synthetic support request", topic:"billing" }),
  }));
  for (const email of ["a@example.test","  first+tag@a.b.test  ","a@" + "b".repeat(249) + ".c"]) assert.equal((await send(email)).status, 200);
  for (const email of ["@example.test","a@.test","a@example.","a@b@c.test","a @example.test","a@example","a@" + ".".repeat(252),"a@" + ".".repeat(100_000)]) {
    assert.equal((await send(email)).status, 400);
  }
  assert.equal((await send("a@example.test","https://evil.test")).status, 403);
  assert.equal(calls, 3);
});
