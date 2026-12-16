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

function loadModule(path, requireModule = () => assert.fail("unexpected module")) {
  const source = readFileSync(new URL(path, import.meta.url), "utf8");
  const compiled = ts.transpileModule(source, { compilerOptions: {
    target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
  } }).outputText;
  const module = { exports: {} };
  new Function("module", "exports", "require", compiled)(module, module.exports, requireModule);
  return module.exports;
}

const retry = loadModule("../../src/lib/dashboard-read-retry.ts");
const bounded = loadModule("../../src/lib/bounded-backend-read.ts");
const { readProjectOverview } = loadModule("../../src/lib/project-overview-read.ts", (path) => {
  if (path === "./bounded-backend-read") return bounded;
  assert.equal(path, "./dashboard-read-retry");
  return retry;
});
const parse = (response) => response.json();

test("overview recovers from a gateway failure or network interruption after one retry", async () => {
  for (const networkError of [false, true]) {
    let calls = 0;
    const result = await readProjectOverview(async (signal) => {
      assert.equal(signal.aborted, false);
      if (++calls === 1) {
        if (networkError) throw new TypeError("fixture network interruption");
        return new Response(null, { status: 503 });
      }
      return Response.json({ name: "Example project" });
    }, parse);
    assert.equal(calls, 2);
    assert.deepEqual(result?.data, { name: "Example project" });
  }
});

test("unauthorized, forbidden, missing and throttled reads never retry or parse error bodies", async () => {
  for (const status of [401, 403, 404, 429, 500]) {
    let calls = 0;
    const result = await readProjectOverview(async () => {
      calls++;
      return new Response("private upstream body", { status });
    }, () => { assert.fail("parsed an error body"); });
    assert.equal(calls, 1);
    assert.equal(result?.status, status);
    assert.equal(result?.data, null);
  }
});

test("a broken success body is not retried; persistent gateway failures stop after two reads", async () => {
  let calls = 0;
  const badBody = await readProjectOverview(async () => {
    calls++;
    return new Response("not json");
  }, parse);
  assert.equal(badBody?.data, null);
  assert.equal(calls, 1);
  calls = 0;
  const gateway = await readProjectOverview(async () => {
    calls++;
    return new Response(null, { status: 503 });
  }, parse);
  assert.equal(gateway?.status, 503);
  assert.equal(calls, 2);
});

test("a stalled read is aborted and cannot schedule a retry beyond the overall budget", async () => {
  let signal;
  let calls = 0;
  const result = await readProjectOverview((requestSignal) => {
    signal = requestSignal;
    calls++;
    return new Promise(() => {});
  }, parse, 20);
  assert.equal(result, null);
  assert.equal(signal?.aborted, true);
  assert.equal(calls, 1);
});

test("overview preserves access decisions and offers a manual refresh in the project scope", () => {
  const page = readFileSync(new URL("../../src/app/dashboard/projects/[projectId]/page.tsx", import.meta.url), "utf8");
  const fallback = readFileSync(new URL("../../src/components/dashboard-unavailable.tsx", import.meta.url), "utf8");
  assert.match(page, /status === 404\) notFound\(\)/);
  assert.match(page, /status === 401\) redirect\("\/login"\)/);
  assert.match(page, /status === 403\)\s+return <p role="alert"/);
  assert.match(page, /<DashboardUnavailable scope="project"/);
  assert.match(fallback, /automatic = scope === "console" && transient/);
  assert.match(fallback, /scope === "project"[\s\S]*?router\.refresh\(\)/);
});


test("project inventory failure keeps authenticated account navigation and independently authorized pages", () => {
  const layout = readFileSync(new URL("../../src/app/dashboard/layout.tsx", import.meta.url), "utf8");
  const sidebar = readFileSync(new URL("../../src/components/dashboard-sidebar.tsx", import.meta.url), "utf8");
  const fallback = readFileSync(new URL("../../src/components/dashboard-unavailable.tsx", import.meta.url), "utf8");
  // Preserve the profile authentication boundary and handle explicit session failure.
  assert.ok(layout.includes('response.status === 401 || response.status === 403) redirect("/login")'));
  assert.ok(layout.includes('projectResponse?.status === 401) redirect("/login")'));
  assert.ok(layout.includes("!Array.isArray(projectResponse.data)"));
  assert.ok(layout.includes("const projects = projectsUnavailable ? []"));
  assert.ok(layout.includes("projectsUnavailable={projectsUnavailable}"));
  assert.ok(layout.includes("{projectsUnavailable && <ProjectInventoryUnavailable />}"));
  assert.ok(layout.includes("{children}"));
  assert.ok(!layout.includes("if (!projectResponse || isTransientDashboardStatus(projectResponse.status))"));
  assert.match(sidebar, /project=\{projectsUnavailable\s*\?\s*<span[^>]*>Projects unavailable<\/span>/);
  assert.ok(sidebar.includes('href: "/dashboard/account"'));
  const partial = fallback.slice(fallback.indexOf("export function ProjectInventoryUnavailable"));
  assert.ok(partial.includes("router.refresh()"));
  assert.ok(!partial.includes("setTimeout"));
  assert.ok(!partial.includes("useEffect"));
});
