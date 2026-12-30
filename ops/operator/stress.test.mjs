import assert from "node:assert/strict";
import test from "node:test";
import worker from "./worker.mjs";

const origin = "https://ops.hookstride.com";
const id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa";
const path = "/api/tickets/" + id;
const request = (url, opts = {}) => new Request(origin + url, {
  ...opts, headers: {"Cf-Access-Jwt-Assertion": "assertion", ...opts.headers},
});
const post = (url, body, extra = {}) => request(url, {
  method: "POST", body, ...extra,
  headers: {Origin: origin, "Content-Type": "application/json", ...extra.headers},
});
const checks = {database: true, cache: true, delivery_pipeline: true};

test("5000 mixed requests in waves of 100 preserve authorization and error boundaries", async t => {
  let upstream = 0, backups = 0, assets = 0;
  t.mock.method(globalThis, "fetch", async (url, options) => {
    upstream++;
    assert.equal(options.redirect, "manual");
    assert.equal(options.cache, "no-store");
    if (url.endsWith("/status/")) return Response.json({checks});
    if (options.headers["X-Hookstride-Operator-Assertion"] === "denied") return new Response(null, {status: 403});
    if (url.includes("status=broken")) throw Error("backend down");
    if (url.includes("scope=health")) return Response.json({authorized: true});
    if (options.method === "POST") return Response.json({status: "resolved"});
    return Response.json({tickets: [], days: 7});
  });
  const env = {
    BACKUPS: {get: async () => {backups++; return null;}},
    ASSETS: {fetch: async () => {assets++; return new Response("asset");}},
  };
  const cases = [
    () => [request("/api/tickets"), 200],
    () => [request("/api/customers"), 200],
    () => [request("/api/projects/" + id + "/events/" + id), 200],
    () => [request("/api/audit"), 200],
    () => [request("/api/overview?days=7&include_operations=0"), 200],
    () => [request("/api/health"), 200],
    () => [request("/api/tickets", {headers: {"Cf-Access-Jwt-Assertion": "denied"}}), 403],
    () => [new Request(origin + "/api/tickets"), 403],
    () => [request("/api/unknown"), 404],
    () => [post(path, "{}", {headers: {Origin: "https://evil.example"}}), 403],
    () => [post(path, "x".repeat(24001)), 413],
    () => [post("/api/customers", "{}"), 405],
    () => [request("/api/overview?days=7&days=30"), 400],
    () => [request("/api/tickets?status=broken"), 503],
    () => [post(path, '{"status":"resolved"}'), 200],
    () => [request("/"), 200],
    () => [request("/overview"), 200],
    () => [request("/api/tickets?x=" + "a".repeat(1501)), 400],
    () => [request("/api/tickets/" + id, {method: "DELETE"}), 405],
    () => [request("/api/overview", {headers: {"Cf-Access-Jwt-Assertion": "denied"}}), 403],
  ];
  for (let i = 0; i < 5000; i += 100) {
    await Promise.all(Array.from({length: 100}, async (_, j) => {
      const [req, status] = cases[(i + j) % cases.length]();
      const res = await worker.fetch(req, env);
      assert.equal(res.status, status, req.url);
      assert.match(res.headers.get("cache-control"), /no-store/);
      await res.arrayBuffer();
    }));
  }
  assert.equal(upstream, 2750);
  assert.equal(backups, 250);
  assert.equal(assets, 500);
});

test("broken request streams return controlled non-cacheable errors", async () => {
  const stream = new ReadableStream({start(controller) {controller.error(Error("broken stream"));}});
  const res = await worker.fetch(post(path, stream, {duplex: "half"}), {});
  assert.equal(res.status, 400);
  assert.match(res.headers.get("cache-control"), /no-store/);
});

test("upstream 401 clears access rather than appearing as temporary service failure", async t => {
  t.mock.method(globalThis, "fetch", async () => new Response(null, {status: 401}));
  for (const url of ["/api/overview", "/api/health", "/api/tickets"]) {
    assert.equal((await worker.fetch(request(url), {})).status, 403);
  }
});


test("2000 new Ops report and announcement requests preserve route and write isolation", async t => {
  let calls = 0;
  t.mock.method(globalThis, "fetch", async (url, options) => {
    calls++;
    assert.equal(options.redirect, "manual");
    assert.match(url,/^https:\/\/api\.hookstride\.com\/internal\/operator\/(support-reports|announcements)\//);
    if (options.method === "POST") assert.match(url,/\/announcements\/$/);
    if (options.headers["X-Hookstride-Operator-Assertion"] === "denied") return new Response(null,{status:403});
    return Response.json({ok:true});
  });
  const cases = [
    () => [request("/api/support-reports?days=30"),200],
    () => [request("/api/announcements"),200],
    () => [post("/api/announcements",'{"action":"withdraw"}'),200],
    () => [post("/api/support-reports","{}"),405],
    () => [post("/api/announcements","{}",{headers:{Origin:"https://evil.example"}}),403],
    () => [post("/api/announcements","x".repeat(24001)),413],
    () => [new Request(origin+"/api/announcements"),403],
    () => [request("/api/support-reports",{headers:{"Cf-Access-Jwt-Assertion":"denied"}}),403],
  ];
  for (let i=0;i<2000;i+=100) await Promise.all(Array.from({length:100},async (_,j)=>{
    const [req,status] = cases[(i+j)%cases.length]();
    const response = await worker.fetch(req,{});
    assert.equal(response.status,status);
    assert.match(response.headers.get("cache-control"),/no-store/);
    await response.arrayBuffer();
  }));
  assert.equal(calls,1000);
});
