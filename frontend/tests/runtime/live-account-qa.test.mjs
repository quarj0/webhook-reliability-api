import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { test } from "node:test";

const script = new URL("../../scripts/live-account-qa.mjs", import.meta.url);
const project = "11111111-1111-4111-8111-111111111111";
const peer = "22222222-2222-4222-8222-222222222222";
const rawKey = "whrk_0123456789abcdef_" + "A".repeat(43);
const rawControl = "whrctl_0123456789abcdef_" + "a".repeat(43);

function runQA({ empty404 = false, wrong404 = false, diagnostic, exportBody, exportCSV, siblingStatus = 200 } = {}) {
  const fixture = {
    project, peer, empty404, wrong404, diagnostic, exportBody, exportCSV, siblingStatus,
  };
  return spawnSync(process.execPath, ["--input-type=module", "--eval", `
    const config = ${JSON.stringify(fixture)};
    const root = "/control/v1/projects/" + config.project + "/";
    const billing = {
      subscription: {}, plans: {
        team: {currency: "GHS", amount_minor: 1000},
        flex: {currency: "GHS", amount_minor: 1000},
      }, records: [],
    };
    globalThis.fetch = async (input) => {
      const {pathname: path, searchParams: params} = new URL(input);
      if (path === "/control/v1/me/") return Response.json({user: {email: "qa@example.test"}});
      if (path === "/control/v1/projects/") {
        return Response.json([config.project, config.peer].map(id => ({id, account_id: "fixture"})));
      }
      if (path === "/control/v1/projects/" + config.peer + "/billing/") {
        return Response.json(billing, {status: config.siblingStatus});
      }
      if (path === root + "billing/") return Response.json(billing);
      if (path === root + "destinations/") return Response.json({count: 0, results: []});
      if (path.startsWith(root + "incoming/")) {
        return Response.json({sources: [], routes: [], bindings: [], keys: []});
      }
      if (path === root + "events/") {
        if (params.has("http_status")) return Response.json({}, {status: 400});
        return Response.json(config.diagnostic ? {count: 1, results: [{id: "fixture-event"}]}
          : {count: 0, results: []});
      }
      if (path === root + "events/fixture-event/") {
        return Response.json({id: "fixture-event", attempts: [config.diagnostic]});
      }
      if (path === root + "events/export/") {
        if (config.empty404 || config.wrong404) {
          return Response.json({code: config.wrong404 ? "NOT_FOUND" : "NO_EVENTS_TO_EXPORT"},
            {status: 404});
        }
        const headers = {"Content-Disposition": "attachment; filename=test"};
        if (params.get("export_type") === "json") {
          const results = config.exportBody ? [{attempts: [{response_body: config.exportBody}]}]
            : config.diagnostic ? [{id: "fixture-event", attempts: [config.diagnostic]}] : [];
          return Response.json({results}, {headers});
        }
        const row = config.exportCSV || (config.diagnostic ? "fixture-event,test,api,fixture,delivered" : "");
        return new Response("event_id,event_type,origin,destination,status\\r\\n" + row, {headers});
      }
      throw new Error("Unexpected QA fixture route");
    };
    await import(${JSON.stringify(script.href)});
  `], {
    encoding: "utf8",
    env: {
      ...process.env,
      HOOKSTRIDE_LIVE_BACKEND_URL: "https://fixture.invalid",
      HOOKSTRIDE_QA_CONTROL_TOKEN: "whrctl_fixture",
      HOOKSTRIDE_QA_PROJECT_ID: project,
      HOOKSTRIDE_QA_EMAIL: "qa@example.test",
    },
  });
}

test("accepts both supported empty exports and rejects an unrelated 404", () => {
  assert.equal(runQA().status, 0);
  assert.equal(runQA({empty404: true}).status, 0);
  assert.match(runQA({wrong404: true}).stderr, /empty export response/);
});

test("detects raw secrets in body strings and exports while allowing masked keys", () => {
  const diagnostic = runQA({diagnostic: {request_body: JSON.stringify({access_token: rawControl})}});
  assert.equal(diagnostic.status, 1);
  assert.match(diagnostic.stderr, /raw control token/);
  assert(!diagnostic.stderr.includes(rawControl));
  const exported = runQA({exportBody: JSON.stringify({any_field: rawKey})});
  assert.equal(exported.status, 1);
  assert.match(exported.stderr, /raw delivery API key/);
  assert(!exported.stderr.includes(rawKey));
  const masked = runQA({diagnostic: {request_body: "whrk_0123456789abcdef_...zzzz"}, empty404: false});
  assert.equal(masked.status, 0);
  const csv = runQA({exportCSV: rawControl});
  assert.equal(csv.status, 1);
  assert.match(csv.stderr, /CSV export includes a raw control token/i);
  assert(!csv.stderr.includes(rawControl));
});

test("a failed sibling billing request fails account QA", () => {
  const result = runQA({siblingStatus: 500});
  assert.equal(result.status, 1);
  assert.match(result.stderr, /HTTP 500.*billing/);
  assert.doesNotMatch(result.stdout, /groups passed/);
});
