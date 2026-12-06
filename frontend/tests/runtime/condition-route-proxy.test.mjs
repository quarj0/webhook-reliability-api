import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

const source = readFileSync(new URL("../../src/app/api/control/[...parts]/route.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText;
const project = "00000000-0000-4000-8000-000000000001";
const routeId = "00000000-0000-4000-8000-000000000002";
const path = ["projects", project, "incoming", "condition-routes", routeId];
const good = '{"conditions":{"mode":"all","rules":[{"path":"flag","op":"eq","value":true}]}}';

function fixture({ token = "fixture-session", status = 200, sameOrigin = true } = {}) {
  const seen = [];
  const modules = {
    "next/server": { NextResponse: { json: (data, options) => ({ data, ...options }) } },
    "@/lib/backend": {
      djangoFetch(url, options, auth) {
        seen.push({ url, options, auth });
        return { status, body: status === 200 ? { id: routeId, conditions: JSON.parse(good).conditions } : { detail: "Not available." } };
      },
      readResponse(response) { return response.body; },
    },
    "@/lib/session": { sessionToken: () => token, validRequestOrigin: () => sameOrigin },
  };
  const module = { exports: {} };
  vm.runInNewContext(compiled, { exports: module.exports, module, require: name => modules[name], TextEncoder });
  return {
    seen,
    send: (body = good, parts = path) => module.exports.PATCH({ text: async () => body }, {
      params: Promise.resolve({ parts }),
    }),
  };
}

test("only a signed-in same-origin typed PATCH is forwarded unchanged and never falls back on 404", async () => {
  for (const status of [200, 404]) {
    const fx = fixture({ status });
    const reply = await fx.send();
    assert.equal(reply.status, status);
    assert.equal(reply.headers["Cache-Control"], "private, no-store");
    assert.equal(fx.seen.length, 1);
    assert.equal(fx.seen[0].url, "/control/v1/projects/" + project + "/incoming/condition-routes/" + routeId + "/");
    assert.equal(fx.seen[0].options.method, "PATCH");
    assert.equal(fx.seen[0].options.body, good);
    assert.equal(fx.seen[0].auth, "fixture-session");
  }
});

test("bad origin, session, route, write fields and size are rejected before Django", async () => {
  const offOrigin = fixture({ sameOrigin: false });
  assert.equal((await offOrigin.send()).status, 403);
  assert.equal(offOrigin.seen.length, 0);
  const signedOut = fixture({ token: "" });
  assert.equal((await signedOut.send()).status, 401);
  assert.equal(signedOut.seen.length, 0);
  const fx = fixture();
  assert.equal((await fx.send(good, [...path.slice(0, 3), "routes", routeId])).status, 404);
  assert.equal((await fx.send('{"conditions":{},"endpoint":"another"}')).status, 400);
  assert.equal((await fx.send("{")).status, 400);
  assert.equal((await fx.send(" ".repeat(16385))).status, 413);
  assert.equal(fx.seen.length, 0);
});
