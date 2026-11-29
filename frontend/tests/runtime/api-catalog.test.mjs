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
  assert.ok(endpoints.every(e => !e.path.startsWith("/go/") && !e.path.includes("recovery-notices")));
});
test("documented destination, alert and ingress operations remain present", () => {
  const byKey = new Map(endpoints.map(e => [e.method + " " + e.path, e]));
  for (const key of [
  "GET /control/v1/projects/{project_id}/destinations/",
  "POST /control/v1/projects/{project_id}/destinations/",
  "GET /control/v1/projects/{project_id}/destinations/{destination_id}/",
  "PATCH /control/v1/projects/{project_id}/destinations/{destination_id}/",
  "DELETE /control/v1/projects/{project_id}/destinations/{destination_id}/",
  "POST /control/v1/projects/{project_id}/destinations/{destination_id}/rotate-secret/",
  "GET /control/v1/projects/{project_id}/destinations/{destination_id}/health/",
  "GET /control/v1/projects/{project_id}/alerts/",
  "PUT /control/v1/projects/{project_id}/alerts/",
  "POST /control/v1/projects/{project_id}/alerts/test/",
  "POST /control/v1/projects/{project_id}/api-keys/{key_id}/rotate/",
  "POST /control/v1/projects/{project_id}/api-keys/{key_id}/delete/",
  "GET /control/v1/projects/{project_id}/delivery-stats/",
  "GET /api/v1/routes/{id}/",
  "PATCH /api/v1/routes/{id}/",
  "DELETE /api/v1/routes/{id}/",
  "GET /api/v1/reference-bindings/{id}/",
  "DELETE /api/v1/reference-bindings/{id}/",
  "GET /api/v1/inbound-events/{id}/"
]) assert.ok(byKey.has(key), key);
  const health = byKey.get("GET /control/v1/projects/{project_id}/destinations/{destination_id}/health/");
  assert.match(health.description, /eligible development projects/);
  assert.match(health.description, /not a delivery guarantee/);
});
