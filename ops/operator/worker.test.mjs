import assert from "node:assert/strict";
import test from "node:test";
import worker from "./worker.mjs";

const origin = "https://ops.hookstride.com";
const authenticated = path => new Request(origin + path, {
  headers: { "Cf-Access-Jwt-Assertion": "test-assertion", Cookie: "private-cookie" },
});

test("alternate hostnames and unsigned requests cannot reach assets or the API", async () => {
  assert.equal((await worker.fetch(new Request("https://example.workers.dev/"), {})).status, 404);
  for (const path of ["/", "/legacy", "/overview", "/app.mjs", "/_next/static/chunks/app.js", "/api/overview"]) {
    const response = await worker.fetch(new Request(origin + path), {});
    assert.equal(response.status, 403);
    assert.match(response.headers.get("cache-control"), /no-store/);
  }
});

test("a rejected assertion never reaches the status feed or backup bucket", async t => {
  const upstream = t.mock.method(globalThis, "fetch", async (_url, options) => {
    assert.deepEqual(options.headers, {
      "X-Hookstride-Operator-Assertion": "test-assertion", Accept: "application/json",
    });
    assert.equal(options.redirect, "manual");
    return new Response("Private upstream error", { status: 403 });
  });
  const get = t.mock.fn();
  const response = await worker.fetch(authenticated("/api/overview"), { BACKUPS: { get } });
  assert.equal(response.status, 403);
  assert.deepEqual(await response.json(), { error: "operator_access_required" });
  assert.equal(upstream.mock.callCount(), 1);
  assert.equal(get.mock.callCount(), 0);
});

test("returns backup verification only for a verified marker and matching archive", async t => {
  const archive = "20261119T140001Z-" + "a".repeat(32) + ".dump.age";
  const verifiedAt = new Date(Date.now() - 60_000).toISOString();
  t.mock.method(globalThis, "fetch", async url => url.endsWith("/status/")
    ? Response.json({ checks: { database: true, cache: true, delivery_pipeline: true } })
    : Response.json({ days: 7 }));
  const bucket = {
    async get(key) {
      assert.equal(key, "ops/last-verified-backup.json");
      return { size: 200, json: async () => ({ archive, bytes: 195667, completed_at: verifiedAt }) };
    },
    async head(key) {
      assert.equal(key, "postgres/" + archive);
      return { size: 195667 };
    },
  };
  const response = await worker.fetch(authenticated("/api/overview"), { BACKUPS: bucket });
  const data = await response.json();
  assert.equal(data.operations.service.state, "operational");
  assert.deepEqual(data.operations.backup, { state: "verified", verified_at: verifiedAt });
  assert.equal(JSON.stringify(data).includes(archive), false);
  bucket.head = async () => null;
  const missing = await worker.fetch(authenticated("/api/overview"), { BACKUPS: bucket });
  assert.deepEqual((await missing.json()).operations.backup, { state: "unavailable", verified_at: null });
});

test("daily backup verification becomes overdue after 27 hours", async t => {
  const archive = "20261119T140001Z-" + "a".repeat(32) + ".dump.age";
  t.mock.method(globalThis, "fetch", async url => url.endsWith("/status/")
    ? Response.json({ checks: { database: true, cache: true, delivery_pipeline: true } })
    : Response.json({ days: 7 }));
  for (const [hours, state] of [[24, "verified"], [28, "overdue"]]) {
    const verifiedAt = new Date(Date.now() - hours * 3600000).toISOString();
    const bucket = {
      async get() { return { size: 200, json: async () => ({ archive, bytes: 100, completed_at: verifiedAt }) }; },
      async head() { return { size: 100 }; },
    };
    const response = await worker.fetch(authenticated("/api/overview"), { BACKUPS: bucket });
    assert.deepEqual((await response.json()).operations.backup, { state, verified_at: verifiedAt });
  }
});

test("independent health requires backend authorization before reading status or backups", async t => {
  const upstream = t.mock.method(globalThis, "fetch", async () => new Response(null, { status: 403 }));
  const get = t.mock.fn();
  const response = await worker.fetch(authenticated("/api/health"), { BACKUPS: { get } });
  assert.equal(response.status, 403);
  assert.equal(upstream.mock.callCount(), 1);
  assert.equal(get.mock.callCount(), 0);
});

test("health probe and analytics-only report are independent", async t => {
  const upstream = t.mock.method(globalThis, "fetch", async url => {
    if (url.endsWith("?scope=health")) return Response.json({ authorized: true });
    if (url.endsWith("/status/")) return Response.json({ checks: { database: true, cache: true, delivery_pipeline: true } });
    return Response.json({ days: 7 });
  });
  const get = t.mock.fn(async () => null);
  const env = { BACKUPS: { get } };
  const report = await worker.fetch(authenticated("/api/overview?days=7&include_operations=0"), env);
  assert.deepEqual(await report.json(), { days: 7 });
  assert.equal(get.mock.callCount(), 0);
  const health = await worker.fetch(authenticated("/api/health"), env);
  const data = await health.json();
  assert.equal(data.service.state, "operational");
  assert.equal(data.backup.state, "unknown");
  assert.equal(get.mock.callCount(), 1);
  assert.equal(upstream.mock.callCount(), 3);
});

test("desk uses fixed routes, forwards only the verified assertion and never caches", async t => {
  const upstream = t.mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(url, "https://api.hookstride.com/internal/operator/tickets/?status=open");
    assert.equal(options.method, "GET");
    assert.deepEqual(options.headers, {"X-Hookstride-Operator-Assertion":"test-assertion",Accept:"application/json"});
    return Response.json({tickets:[],next_page:null});
  });
  assert.equal((await worker.fetch(new Request(origin + "/api/tickets"), {})).status, 403);
  assert.equal((await worker.fetch(authenticated("/api/arbitrary"), {})).status, 404);
  const result = await worker.fetch(authenticated("/api/tickets?status=open"), {});
  assert.equal(result.status, 200);
  assert.match(result.headers.get("cache-control"), /no-store/);
  assert.equal(upstream.mock.callCount(),1);
});

test("ticket mutations reject cross-origin, non-JSON, oversized and arbitrary writes", async t => {
  const path = "/api/tickets/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa";
  const upstream = t.mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(url, "https://api.hookstride.com/internal/operator/tickets/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa/");
    assert.equal(options.method, "POST");
    assert.equal(options.headers["Content-Type"], "application/json");
    assert.equal(JSON.parse(new TextDecoder().decode(options.body)).status, "resolved");
    return Response.json({status:"resolved"});
  });
  const post = (target, requestOrigin, type, body) => new Request(origin + target, {
    method:"POST", headers:{"Cf-Access-Jwt-Assertion":"test-assertion", Origin:requestOrigin, "Content-Type":type},
    body,
  });
  assert.equal((await worker.fetch(post(path,"https://attacker.example","application/json","{}"),{})).status,403);
  assert.equal((await worker.fetch(post(path,origin,"text/plain","{}"),{})).status,403);
  assert.equal((await worker.fetch(post(path,origin,"application/json","x".repeat(24001)),{})).status,413);
  assert.equal((await worker.fetch(post("/api/customers",origin,"application/json","{}"),{})).status,405);
  assert.equal(upstream.mock.callCount(),0);
  const result = await worker.fetch(post(path,origin,"application/json",JSON.stringify({status:"resolved"})),{});
  assert.equal(result.status,200);
  assert.deepEqual(await result.json(),{status:"resolved"});
});

test("new shell and legacy desk/report routes remain separate and protected", async () => {
  const seen = [];
  const ASSETS = {fetch: async request => {
    seen.push(new URL(request.url).pathname);
    return new Response('<script>console.log("shell")</script>',{headers:{"Content-Type":"text/html"}});
  }};
  const shell = await worker.fetch(authenticated("/"),{ASSETS});
  assert.equal(shell.status,200);
  const csp=shell.headers.get("Content-Security-Policy");
  const { NEXT_SCRIPT_HASHES }=await import("./web/.next/operator-csp.generated.mjs");
  assert.ok(NEXT_SCRIPT_HASHES.length>0);
  for (const hash of NEXT_SCRIPT_HASHES) assert.ok(csp.includes(hash));
  assert.ok(!csp.split("; style-src")[0].includes("unsafe-inline"));
  const legacy=await worker.fetch(authenticated("/legacy"),{ASSETS});
  assert.equal(legacy.status,200);
  assert.match(legacy.headers.get("Content-Security-Policy"),/script-src 'self'; style-src 'self'/);
  assert.equal((await worker.fetch(authenticated("/overview"),{ASSETS})).status,200);
  assert.equal((await worker.fetch(authenticated("/_next/static/chunks/app.js"),{ASSETS})).status,200);
  for (const path of ["/legacy/desk.html","/index.html","/_next/static/chunks/app.js.map","/_next/static/%2e%2e/private.txt","/api/refunds","/api/workspaces"]) assert.equal((await worker.fetch(authenticated(path),{ASSETS})).status,404);
  assert.deepEqual(seen,["/index.html","/legacy/desk.html","/legacy/index.html","/_next/static/chunks/app.js"]);
});


test("desk preserves retryable cache outages without replaying writes or exposing upstream errors", async t => {
  let status = 503;
  const upstream = t.mock.method(globalThis, "fetch", async () =>
    status === 200 ? Response.json({tickets:[]}) :
      new Response("private cache error", {status}));
  const path = "/api/tickets/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa";
  const response = await worker.fetch(authenticated("/api/tickets"), {});
  assert.equal(response.status,503);
  assert.deepEqual(await response.json(),{error:"desk_unavailable"});
  assert.match(response.headers.get("cache-control"),/no-store/);
  const write = await worker.fetch(new Request(origin+path,{
    method:"POST", headers:{"Cf-Access-Jwt-Assertion":"test-assertion",
      Origin:origin,"Content-Type":"application/json"}, body:"{}",
  }),{});
  assert.equal(write.status,503);
  assert.equal(upstream.mock.callCount(),2);
  status = 429;
  assert.equal((await worker.fetch(authenticated("/api/tickets"),{})).status,429);
  status = 403;
  assert.equal((await worker.fetch(authenticated("/api/tickets"),{})).status,403);
  status = 200;
  assert.equal((await worker.fetch(authenticated("/api/tickets"),{})).status,200);
  assert.equal(upstream.mock.callCount(),5);
});

test("new desk forwards only authorized support and audit paths", async t => {
  const id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee";
  const root = "/internal/operator/support/";
  const upstream = t.mock.method(globalThis, "fetch", async (url, options) => {
    assert.ok(url === "https://api.hookstride.com" + root + "?page=2" ||
      url === "https://api.hookstride.com" + root + id + "/reply/");
    assert.equal(options.headers["X-Hookstride-Operator-Assertion"], "test-assertion");
    assert.equal(options.headers.Cookie, undefined);
    return Response.json({ ok: true });
  });
  assert.equal((await worker.fetch(new Request(origin + root), {})).status, 403);
  const read = await worker.fetch(authenticated(root + "?page=2"), {});
  assert.equal(read.status, 200);
  assert.match(read.headers.get("cache-control"), /no-store/);
  const reply = (target, headers = {}) => new Request(origin + target, {
    method: "POST", body: "{}", headers: {
      "Cf-Access-Jwt-Assertion": "test-assertion", Origin: origin,
      "Content-Type": "application/json", ...headers,
    },
  });
  assert.equal((await worker.fetch(reply(root + id + "/reply/"), {})).status, 200);
  assert.equal((await worker.fetch(reply(root + id + "/reply/", {Origin:"https://invalid.example"}), {})).status, 403);
  assert.equal((await worker.fetch(reply("/internal/operator/audit/"), {})).status, 405);
  assert.equal((await worker.fetch(reply("/internal/operator/commercial-settings/"), {})).status, 405);
  assert.equal(upstream.mock.callCount(), 2);
});

test("refund decisions only forward exact same-origin UUID paths", async t => {
  const exact = "/internal/operator/billing/refunds/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/";
  const upstream = t.mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(url, "https://api.hookstride.com" + exact);
    assert.equal(options.method, "POST");
    assert.equal(options.headers["X-Hookstride-Operator-Assertion"], "test-assertion");
    return Response.json({ executesRefund: false });
  });
  const req = (target, source = origin) => new Request(origin + target, {
    method: "POST", body: "{}", headers: {
      "Cf-Access-Jwt-Assertion": "test-assertion", Origin: source,
      "Content-Type": "application/json",
    },
  });
  assert.equal((await worker.fetch(req(exact), {})).status, 200);
  assert.equal((await worker.fetch(req(exact, "https://invalid.example"), {})).status, 403);
  assert.equal((await worker.fetch(req(exact + "execute/"), {})).status, 405);
  assert.equal(upstream.mock.callCount(), 1);
});

test("workspace actions forward the precise workspace slug route", async t => {
  const exact = "/internal/operator/workspaces/scoped-flex/actions/";
  const upstream = t.mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(url, "https://api.hookstride.com" + exact);
    assert.equal(options.method, "POST");
    return Response.json({ ok: true });
  });
  const req = target => new Request(origin + target, {
    method: "POST", body: "{}", headers: {
      "Cf-Access-Jwt-Assertion": "test-assertion", Origin: origin,
      "Content-Type": "application/json",
    },
  });
  assert.equal((await worker.fetch(req(exact), {})).status, 200);
  assert.equal((await worker.fetch(req(exact + "other/"), {})).status, 405);
  assert.equal(upstream.mock.callCount(), 1);
});

test("the provider report API is strictly read-only and the publication route is exact", async t => {
  const root = "/internal/operator/incidents/";
  const listing = root + "provider/123/";
  const publish = root + "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/publish/";
  const upstream = t.mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(url, "https://api.hookstride.com" + (options.method === "POST" ? publish : listing));
    return Response.json({ ok: true });
  });
  const post = target => new Request(origin + target, {
    method: "POST", body: "{}", headers: {
      "Cf-Access-Jwt-Assertion": "test-assertion", Origin: origin,
      "Content-Type": "application/json",
    },
  });
  assert.equal((await worker.fetch(authenticated(listing), {})).status, 200);
  assert.equal((await worker.fetch(post(listing), {})).status, 405);
  assert.equal((await worker.fetch(post(publish), {})).status, 200);
  assert.equal((await worker.fetch(post(publish + "retry/"), {})).status, 405);
  assert.equal(upstream.mock.callCount(), 2);
});

test("destination hold forwarding is limited to the exact pause route", async t => {
  const base = "/internal/operator/delivery/destinations/";
  const exact = base + "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/pause/";
  const upstream = t.mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(url, "https://api.hookstride.com" + exact);
    assert.equal(options.method, "POST");
    return Response.json({ runtime: "django", inFlightMayComplete: true });
  });
  const req = target => new Request(origin + target, {
    method: "POST", body: "{}", headers: {
      "Cf-Access-Jwt-Assertion": "test-assertion", Origin: origin,
      "Content-Type": "application/json",
    },
  });
  assert.equal((await worker.fetch(req(exact), {})).status, 200);
  assert.equal((await worker.fetch(req(base + "not-an-id/pause/"), {})).status, 405);
  assert.equal(upstream.mock.callCount(), 1);
});

test("pending Go hold receipts retain 202 on the authorized destination write", async t => {
  const exact = "/internal/operator/delivery/destinations/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/pause/";
  const pending = {status:"pending", runtime:"go", applied:false, holdVersion:null};
  const upstream = t.mock.method(globalThis, "fetch", async (_url, options) => {
    assert.equal(options.headers["X-Hookstride-Operator-Assertion"], "test-assertion");
    return Response.json(pending, {status:202});
  });
  const post = (path, source = origin) => new Request(origin + path, {
    method:"POST", headers:{"Cf-Access-Jwt-Assertion":"test-assertion",
      Origin:source,"Content-Type":"application/json"}, body:"{}",
  });
  assert.equal((await worker.fetch(post(exact, "https://different.invalid"), {})).status, 403);
  assert.equal(upstream.mock.callCount(), 0);
  const result = await worker.fetch(post(exact), {});
  assert.equal(result.status, 202);
  assert.match(result.headers.get("cache-control"), /no-store/);
  assert.deepEqual(await result.json(), pending);
  assert.equal(upstream.mock.callCount(), 1);
  const unrelated = await worker.fetch(authenticated("/internal/operator/delivery/"), {});
  assert.equal(unrelated.status, 503);
  assert.deepEqual(await unrelated.json(), {error:"desk_unavailable"});
});

test("only cross-runtime workspace hold pending receipts can be forwarded", async t => {
  const path = "/internal/operator/workspaces/scoped-ops/actions/";
  const pending = {action:"suspend_workspace", runtime:"cross_runtime", status:"pending", applied:false};
  let upstreamData = pending;
  t.mock.method(globalThis, "fetch", async () => Response.json(upstreamData, {status:202}));
  const post = () => new Request(origin + path, {
    method:"POST", headers:{"Cf-Access-Jwt-Assertion":"test-assertion",
      Origin:origin,"Content-Type":"application/json"}, body:"{}",
  });
  const result = await worker.fetch(post(), {});
  assert.equal(result.status, 202);
  assert.deepEqual(await result.json(), pending);
  upstreamData = {...pending, action:"restore_workspace"};
  const restore = await worker.fetch(post(), {});
  assert.equal(restore.status, 202);
  assert.deepEqual(await restore.json(), upstreamData);
  upstreamData = {...pending, action:"grant_flex_credits"};
  assert.equal((await worker.fetch(post(), {})).status, 503);
});
