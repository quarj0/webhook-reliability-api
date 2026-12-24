import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
const raw = readFileSync(new URL("../../src/data/api-catalog.json", import.meta.url), "utf8");
const mirror = readFileSync(new URL("../../../apps/webhooks/docs_catalog.json", import.meta.url), "utf8");
const { endpoints, groups } = JSON.parse(raw);
test("documentation catalogs match and contain unique operations", () => {
  assert.equal(raw, mirror);
  const keys = endpoints.map(e => e.method + " " + e.path);
  assert.equal(new Set(keys).size, keys.length);
  assert.ok(endpoints.every(e => groups.some(g => g.id === e.group)));
  assert.ok(endpoints.every(e => typeof e.description === "string" && e.description.length > 0));
  assert.ok(endpoints.every(e => /^\/(api|control)\/v2\//.test(e.path) && !e.path.includes("recovery-notices")));
});
test("documented destination, alert and ingress operations remain present", () => {
  const byKey = new Map(endpoints.map(e => [e.method + " " + e.path, e]));
  for (const key of [
  "DELETE /control/v2/projects/{project_id}/destinations/{destination_id}/",
  "GET /control/v2/projects/{project_id}/destinations/{destination_id}/health/",
  "GET /control/v2/projects/{project_id}/alerts/",
  "PUT /control/v2/projects/{project_id}/alerts/",
  "PATCH /control/v2/projects/{project_id}/alerts/",
  "GET /control/v2/projects/{project_id}/recovery-alerts/",
  "PUT /control/v2/projects/{project_id}/recovery-alerts/",
  "POST /control/v2/projects/{project_id}/alerts/test/",
  "POST /control/v2/projects/{project_id}/api-keys/{key_id}/rotate/",
  "POST /control/v2/projects/{project_id}/api-keys/{key_id}/delete/",
  "GET /control/v2/projects/{project_id}/incoming/route-lifecycle/",
  "PATCH /control/v2/projects/{project_id}/incoming/route-lifecycle/{route_id}/",
  "DELETE /control/v2/projects/{project_id}/incoming/route-lifecycle/{route_id}/",
  "GET /control/v2/projects/{project_id}/incoming/bindings/",
  "GET /api/v2/sources/catalog/"
]) assert.ok(byKey.has(key), key);
  const health = byKey.get("GET /control/v2/projects/{project_id}/destinations/{destination_id}/health/");
  assert.match(health.description, /commissioned runtime/);
  assert.match(health.description, /not a delivery guarantee/);
});

test("canonical controls use control tokens and obsolete v1 aliases are not advertised", () => {
  const byKey = new Map(endpoints.map(e => [e.method + " " + e.path, e]));
  for (const [method, alternative, canonical] of [
  [
    "GET",
    "/control/v2/projects/{project_id}/destinations/",
    "/api/v1/endpoints/"
  ],
  [
    "POST",
    "/control/v2/projects/{project_id}/destinations/",
    "/api/v1/endpoints/"
  ],
  [
    "GET",
    "/control/v2/projects/{project_id}/destinations/{destination_id}/",
    "/api/v1/endpoints/{id}/"
  ],
  [
    "PATCH",
    "/control/v2/projects/{project_id}/destinations/{destination_id}/",
    "/api/v1/endpoints/{id}/"
  ],
  [
    "POST",
    "/control/v2/projects/{project_id}/destinations/{destination_id}/rotate-secret/",
    "/api/v1/endpoints/{id}/rotate-secret/"
  ],
  [
    "GET",
    "/control/v2/projects/{project_id}/delivery-stats/",
    "/api/v1/stats/"
  ]
]) {
    assert.ok(!byKey.has(method + " " + canonical));
    if (alternative.endsWith("/delivery-stats/")) {
      assert.equal(byKey.get("GET /api/v2/stats/")?.auth, "project");
    } else assert.equal(byKey.get(method + " " + alternative)?.auth, "control");
  }
});

test("notification limit and recovery documentation use existing contracts, not duplicate delivery cards", () => {
  const byKey = new Map(endpoints.map(e => [e.method + " " + e.path, e]));
  const limit = byKey.get("PATCH /control/v2/projects/{project_id}/alerts/");
  assert.deepEqual(limit.body, { alerts_per_hour: 2 });
  assert.equal(limit.response.max_alerts_per_hour, 5);
  assert.match(limit.description, /does not reset/);
  assert.match(byKey.get("GET /control/v2/projects/{project_id}/recovery-alerts/").description, /otherwise 404/);
  for (const [method, canonical] of [["GET", "GET"], ["POST", "PUT"]]) {
    assert.equal(byKey.get(method + " /control/v2/projects/{project_id}/destinations/{destination_id}/delivery/")?.auth, "control");
    assert.ok(!byKey.has(canonical + " /api/v1/destinations/{id}/delivery/"));
  }
});

test("all static documentation fragments resolve to existing sections or unique endpoint cards", () => {
  const read = path => readFileSync(new URL(path, import.meta.url), "utf8");
  const sources = [
    "../../src/app/docs/page.tsx", "../../src/components/docs-reference-content.tsx",
    "../../src/components/docs-shell.tsx", "../../src/app/integrations/page.tsx",
  ].map(read);
  const endpointIds = endpoints.map(e => "endpoint-" + e.method.toLowerCase() + "-" +
    e.path.replace(/[^a-z0-9]+/gi, "-").replace(/^-|-$/g, "").toLowerCase());
  assert.equal(new Set(endpointIds).size, endpointIds.length);
  const ids = new Set([...sources.slice(0,3).flatMap(s =>
    [...s.matchAll(/\bid="([^"]+)"/g)].map(m => m[1])),
    ...groups.map(g => g.id), ...endpointIds]);
  for (const source of sources) for (const match of source.matchAll(/(?:href=|\[)"(?:\/docs)?#([^"]+)"/g))
    assert.ok(ids.has(match[1]), "Missing documentation fragment: " + match[1]);
});

test("advanced routing and payload preview document capability-dependent contracts", () => {
  const byKey = new Map(endpoints.map(e => [e.method + " " + e.path, e]));
  const route = byKey.get("POST /control/v2/projects/{project_id}/incoming/routes/");
  assert.equal(route.auth, "control");
  assert.equal(route.body.conditions.mode, "all");
  assert.deepEqual(route.response.conditions, route.body.conditions);
  assert.match(route.description, /advanced_conditions: true/);
  assert.match(route.description, /older servers may ignore them/);
  assert.ok(byKey.has("GET /control/v2/projects/{project_id}/incoming/sources/"));
  assert.ok(!byKey.has("POST /api/v1/routes/"));
  const preview = byKey.get("POST /control/v2/projects/{project_id}/delivery-preview/");
  assert.equal(preview.auth, "control");
  assert.equal(preview.body.payload_format, "mapped");
  assert.equal(Buffer.byteLength(preview.response.body), preview.response.bytes);
  assert.deepEqual(JSON.parse(preview.response.body), {event:"order.completed",order_id:"example-123"});
  assert.match(preview.description, /no delivery/);
  assert.ok(byKey.has("GET /control/v2/projects/{project_id}/delivery-preview/"));
});
