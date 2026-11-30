#!/usr/bin/env node
/**
 * Real account QA against deployed dev, with no writes or payment attempts.
 *
 * Required: HOOKSTRIDE_QA_CONTROL_TOKEN, HOOKSTRIDE_QA_PROJECT_ID,
 * HOOKSTRIDE_QA_EMAIL. All are local environment values; never commit them.
 */
import assert from "node:assert/strict";

const base = (
  process.env.HOOKSTRIDE_LIVE_BACKEND_URL || "https://api-dev.hookstride.com"
).replace(/\/$/, "");
const token = (process.env.HOOKSTRIDE_QA_CONTROL_TOKEN || "").trim();
const projectId = (process.env.HOOKSTRIDE_QA_PROJECT_ID || "").trim();
const expectedEmail = (process.env.HOOKSTRIDE_QA_EMAIL || "")
  .trim()
  .toLowerCase();

assert(
  token.startsWith("whrctl_"),
  "Provide an MFA-verified control token in your shell",
);
assert(/^[0-9a-f-]{36}$/i.test(projectId), "Provide a QA project UUID");
assert(
  /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(expectedEmail),
  "Provide expected QA account email",
);

const root = "/control/v1/projects/" + projectId + "/";
const results = [];
function passed(name, note = "") {
  results.push({ name, note });
  console.log("PASS " + name + (note ? " — " + note : ""));
}
async function request(path) {
  const response = await fetch(base + path, {
    method: "GET",
    headers: { Authorization: "Bearer " + token, Accept: "application/json" },
    redirect: "manual",
    signal: AbortSignal.timeout(25000),
  });
  return response;
}
async function json200(path) {
  const response = await request(path);
  assert.equal(
    response.status,
    200,
    "HTTP " + response.status + " for " + path + " (no response body logged)",
  );
  return response.json();
}
function object(value, label) {
  assert(
    value && typeof value === "object" && !Array.isArray(value),
    label + " must be an object",
  );
}
function noPlainSecrets(value, label) {
  const text = typeof value === "string" ? value : JSON.stringify(value);
  assert(
    !/\\?"signing_secret\\?"\s*:/.test(text),
    label + " includes signing_secret",
  );
  // Credential characters survive JSON serialization unchanged, even inside
  // a serialized request body. The ellipsis in a masked key cannot match.
  assert(
    !/whrctl_[a-z0-9]{4,32}_[a-z0-9_-]{20,}/i.test(text),
    label + " includes a raw control token",
  );
  assert(
    !/whrk_[a-z0-9]{4,32}_[a-z0-9_-]{20,}/i.test(text),
    label + " includes a raw delivery API key",
  );
  assert(
    !/\b(?:sk_live|sk_test)_[a-z0-9]{10,}/i.test(text),
    label + " includes a Paystack secret",
  );
}
function parseList(data, label) {
  assert(Array.isArray(data?.results), label + " results must be an array");
  assert(
    Number.isInteger(data?.count) && data.count >= data.results.length,
    label + " count must match pagination",
  );
  return data.results;
}

try {
  const me = await json200("/control/v1/me/");
  assert.equal(
    (me.user?.email || "").toLowerCase(),
    expectedEmail,
    "Token belongs to a different account. Stop rather than inspect the wrong user's data.",
  );
  passed("QA identity matches expected account");

  const projects = await json200("/control/v1/projects/");
  assert(Array.isArray(projects), "Project list response must be an array");
  const project = projects.find((p) => p.id === projectId);
  assert(project, "QA project does not belong to this account");
  passed("QA project membership");

  const billing = await json200(root + "billing/");
  object(billing.subscription, "billing subscription");
  object(billing.plans, "billing plan catalog");
  assert(Array.isArray(billing.records), "Billing records must be an array");
  assert(
    billing.plans.team && billing.plans.flex,
    "Team and Flex plans must be available",
  );
  for (const plan of Object.values(billing.plans)) {
    assert(
      plan.currency === "GHS",
      "Plan currency must be GHS for current Ghana configuration",
    );
    assert(Number.isInteger(plan.amount_minor) && plan.amount_minor >= 100);
  }
  for (const row of billing.records) {
    assert(typeof row.reference === "string");
    assert(Number.isInteger(row.amount_minor));
    assert(
      ["pending", "succeeded", "failed", "abandoned", "refunded"].includes(
        row.status,
      ),
    );
  }
  noPlainSecrets(billing, "billing");
  passed(
    "Billing subscription, plans and scoped payment history",
    billing.records.length + " history entries",
  );

  const destinationPayload = await json200(root + "destinations/");
  const destinations = parseList(destinationPayload, "destination list");
  noPlainSecrets(destinationPayload, "destination list");
  for (const dest of destinations) {
    assert(/^https:\/\//.test(dest.url), "Destination must use HTTPS");
    const detail = await json200(root + "destinations/" + dest.id + "/");
    assert.equal(detail.id, dest.id);
    noPlainSecrets(detail, "destination detail");
  }
  passed(
    "Destination list, detail and secret isolation",
    destinationPayload.count + " destinations",
  );

  const [sourcesData, routesData, bindingsData, keysData] = await Promise.all([
    json200(root + "incoming/sources/"),
    json200(root + "incoming/routes/"),
    json200(root + "incoming/bindings/"),
    json200(root + "incoming/registration-keys/"),
  ]);
  for (const [name, data, key] of [
    ["sources", sourcesData, "sources"],
    ["routes", routesData, "routes"],
    ["bindings", bindingsData, "bindings"],
    ["registration keys", keysData, "keys"],
  ]) {
    assert(Array.isArray(data[key]), name + " must be an array");
    noPlainSecrets(data, "incoming " + name);
  }
  passed(
    "Incoming source, route, binding and registration-key visibility",
    sourcesData.sources.length +
      " sources; " +
      routesData.routes.length +
      " routes",
  );

  const eventsPayload = await json200(root + "events/");
  const events = parseList(eventsPayload, "activity");
  noPlainSecrets(eventsPayload, "activity list");
  for (const event of events.slice(0, 5)) {
    const detail = await json200(root + "events/" + event.id + "/");
    assert.equal(detail.id, event.id);
    assert(
      Array.isArray(detail.attempts),
      "Event detail needs delivery attempts",
    );
    noPlainSecrets(detail, "event detail");
  }
  passed(
    "Activity list and detailed delivery attempts",
    eventsPayload.count +
      " events; " +
      Math.min(5, events.length) +
      " detailed",
  );

  for (const [filter, status] of [
    ["status=failed", 200],
    ["origin=incoming", 200],
    ["http_status=999", 400],
  ]) {
    const response = await request(root + "events/?" + filter);
    assert.equal(response.status, status, "Activity filter " + filter);
  }
  passed("Activity filters and validation");

  for (const fmt of ["json", "csv"]) {
    const response = await request(root + "events/export/?export_type=" + fmt);
    if (response.status === 404 && eventsPayload.count === 0) {
      const body = await response.json();
      noPlainSecrets(body, fmt + " export");
      assert.equal(body.code, "NO_EVENTS_TO_EXPORT", fmt + " empty export response");
      continue;
    }
    assert.equal(response.status, 200, fmt + " export status");
    assert.match(response.headers.get("content-disposition") || "", /attachment/);
    const body = await response.text();
    noPlainSecrets(body, fmt + " export");
    if (fmt === "json") {
      const data = JSON.parse(body);
      assert(Array.isArray(data.results), "JSON export must contain results");
      if (eventsPayload.count === 0) {
        assert.equal(data.results.length, 0, "Empty JSON export must contain zero events");
      } else {
        assert(data.results.length > 0, "Nonempty JSON export must contain events");
      }
    } else {
      const lines = body.trimEnd().split(/\r?\n/);
      assert.match(lines[0], /^event_id,event_type,origin,/);
      assert.equal(lines.length === 1, eventsPayload.count === 0, "CSV export row count");
    }
  }
  passed("CSV and JSON Activity exports");

  const peers = projects.filter(
    (p) => p.id !== projectId && p.account_id === project.account_id,
  );
  const sibling = peers[0];
  if (sibling) {
    const data = await json200("/control/v1/projects/" + sibling.id + "/billing/");
    assert(Array.isArray(data.records), "Sibling billing records must be an array");
    noPlainSecrets(data, "sibling billing");
    const own = new Set(billing.records.map((r) => r.reference));
    assert(
      data.records.every((r) => !own.has(r.reference)),
      "Payment history leaked across two projects",
    );
    passed("Sibling-project billing history remains isolated");
  }
  console.log(
    "\nAll " + results.length + " authenticated, read-only QA groups passed.",
  );
  console.log("No payment, destination, incoming source or event was created.");
} catch (error) {
  console.error(
    "\nQA FAILED: " +
      (error instanceof Error ? error.message : "Unknown error"),
  );
  process.exitCode = 1;
}
