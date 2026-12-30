import assert from "node:assert/strict";
import test from "node:test";
import { alertLink } from "../../src/lib/alert-link.ts";

test("email links preserve the project and exact alert target", () => {
  const project = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa";
  const target = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb";
  const base = "/dashboard/projects/" + project;
  const scope = { mode: "production", alert_project: project };
  assert.deepEqual(alertLink(base + "/alerts"), { ...scope, section: "alerts" });
  assert.deepEqual(alertLink(base + "/events/" + target),
    { ...scope, section: "logs", alert_event: target });
  assert.deepEqual(alertLink(base + "/destinations/" + target + "/health"),
    { ...scope, section: "destinations", alert_destination: target });
  for (const path of ["//example.com" + base + "/alerts", base + "/alerts?next=/",
    base + "/events/../alerts", base + "/events/" + target + "#fragment",
    base + "/destinations/" + target, "/dashboard/projects/invalid/alerts"]) {
    assert.equal(alertLink(path), null);
  }
});
