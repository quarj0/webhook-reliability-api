import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import { INTERVAL_MS, MonitorStore, SERVICES } from "../store.mjs";
import { probe, secureOrigin } from "../probe.mjs";

function fixture() {
  const db = new DatabaseSync(":memory:");
  const sql = { exec(query, ...args) { return { toArray: () => db.prepare(query).all(...args) }; } };
  // Durable SQL executes eagerly; emulate its cursor API with actual SQLite.
  sql.exec = (query, ...args) => {
    const rows = db.prepare(query).all(...args);
    return { toArray: () => rows };
  };
  return { store: new MonitorStore(sql), db };
}

const START = Date.UTC(2026, 10, 10, 12);

test("empty and stale samples remain unknown without fabricated availability", () => {
  const { store } = fixture();
  assert.equal(store.report(START).services.api.current, "unknown");
  assert.equal(store.report(START).services.api.availability_percent, null);
  store.record("api", "up", "ok", START, "test-region");
  assert.equal(store.report(START).services.api.current, "up");
  assert.equal(store.report(START + 2 * INTERVAL_MS).services.api.current, "unknown");
  assert.equal(store.report(START).services.api.availability_percent, null);
});

test("a duplicate cannot rewrite an observation or invent an incident", () => {
  const { store, db } = fixture();
  store.record("api", "down", "http_status", START, "test-region");
  store.record("api", "up", "ok", START, "test-region");
  assert.equal(store.report(START).services.api.current, "down");
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM checks").get().n, 1);
  assert.equal(store.report(START).incidents.length, 0);
});

test("two failures open an incident; gaps and unknown samples cannot resolve it", () => {
  const { store } = fixture();
  store.record("api", "down", "http_status", START, "test-region");
  store.record("api", "down", "http_status", START + INTERVAL_MS, "test-region");
  const opened = store.report(START + INTERVAL_MS).incidents[0];
  assert.equal(opened.resolved_at, null);
  store.record("api", "up", "ok", START + 3 * INTERVAL_MS, "test-region");
  store.record("api", "unknown", "missing", START + 4 * INTERVAL_MS, "test-region");
  store.record("api", "up", "ok", START + 5 * INTERVAL_MS, "test-region");
  assert.equal(store.report(START + 5 * INTERVAL_MS).incidents[0].resolved_at, null);
  store.record("api", "up", "ok", START + 6 * INTERVAL_MS, "test-region");
  const resolved = store.report(START + 6 * INTERVAL_MS).incidents[0];
  assert.equal(resolved.id, opened.id);
  assert.equal(resolved.resolved_at, new Date(START + 6 * INTERVAL_MS).toISOString());
});

test("coverage gates availability; planned outages count and future samples are excluded", () => {
  const { store } = fixture();
  for (let index = 0; index < 274; index++) {
    store.record("api", index === 0 ? "down" : "up", "test", START + index * INTERVAL_MS, "test-region");
  }
  const now = START + 273 * INTERVAL_MS;
  const result = store.report(now, 1).services.api;
  assert.equal(result.expected, 288);
  assert.equal(result.observed, 274);
  assert.equal(result.missing_or_unknown, 14);
  assert.equal(result.availability_percent, 99.64);
  store.record("api", "down", "http_status", now + INTERVAL_MS, "test-region");
  assert.equal(store.report(now, 1).services.api.observed, 274);
  assert.equal(store.report(START, 1).services.api.availability_percent, null);
});

test("retention preserves unresolved incidents and public reports omit raw evidence", () => {
  const { store, db } = fixture();
  for (const service of SERVICES) {
    store.record(service, "down", "http_status", START, "test-region");
    store.record(service, "down", "http_status", START + INTERVAL_MS, "test-region");
  }
  const later = START + 400 * 86_400_000;
  store.prune(later);
  const report = store.report(later);
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM checks").get().n, 0);
  assert.equal(report.incidents.length, 4);
  assert.equal(report.last_observation_at, null);
  assert.equal(report.services.api.current, "unknown");
  assert.ok(!JSON.stringify(report).includes("https://"));
  assert.ok(!JSON.stringify(report).includes("http_status"));
});

test("origin configuration rejects unsafe or ambiguous destinations", () => {
  assert.equal(secureOrigin("https://api.hookstride.com/"), "https://api.hookstride.com");
  for (const value of ["http://example.com", "https://user:secret@example.com", "https://example.com/path", "https://example.com?x=1"]) {
    assert.throws(() => secureOrigin(value));
  }
});

test("clock regression cannot publish future incident transitions", () => {
  const { store } = fixture();
  store.record("api", "down", "http_status", START, "test-region");
  store.record("api", "down", "http_status", START + INTERVAL_MS, "test-region");
  store.record("api", "up", "ok", START + 2 * INTERVAL_MS, "test-region");
  store.record("api", "up", "ok", START + 3 * INTERVAL_MS, "test-region");
  assert.equal(store.report(START).incidents.length, 0);
  assert.equal(store.report(START + INTERVAL_MS).incidents[0].resolved_at, null);
  assert.notEqual(store.report(START + 3 * INTERVAL_MS).incidents[0].resolved_at, null);
});

test("probes reject redirects, malformed data and oversized response streams", async () => {
  const redirects = await probe("https://example.com", "ok", async (_url, options) => {
    assert.equal(options.redirect, "manual");
    return new Response("redirect", { status: 302 });
  });
  assert.equal(redirects.result, "down");
  assert.equal((await probe("https://example.com", "ok", async () => Response.json({ status: "ok" }))).result, "up");
  assert.equal((await probe("https://example.com", "ok", async () => new Response("not-json"))).result, "down");
  assert.equal((await probe("https://example.com", "ok", async () => new Response("x".repeat(2049)))).result, "down");
  assert.equal((await probe("https://example.com", null, async () => { throw new Error("secret-error"); })).reason, "connection_or_response_error");
});

test("daily aggregates preserve exact rolling windows across upgrades, gaps and unknown samples", () => {
  const { store: original, db } = fixture();
  const start = Math.floor(START / INTERVAL_MS) - 90 * 288;
  db.prepare(`WITH RECURSIVE slots(n) AS (
    SELECT ? UNION ALL SELECT n+1 FROM slots WHERE n < ?
  ) INSERT INTO checks(service, slot, measured_at, result, reason, region)
    SELECT 'api', n, n*?, CASE WHEN n%11=0 THEN 'unknown' WHEN n%7=0 THEN 'down' ELSE 'up' END,
    'test', 'test-region' FROM slots WHERE n%13<>0`).run(start, start + 90 * 288, INTERVAL_MS);
  db.exec("DELETE FROM monitor_meta WHERE name='daily_counts_v1'");
  const store = new MonitorStore(original.sql);
  const aggregateSize = db.prepare("SELECT COUNT(*) AS n FROM daily_counts").get().n;
  assert.ok(aggregateSize < 300);
  for (const offset of [0, 1, 143, 287]) {
    const end = Math.floor(START / INTERVAL_MS) + offset;
    store.record("api", "up", "test", end * INTERVAL_MS, "test-region");
    store.record("api", "down", "duplicate", end * INTERVAL_MS, "test-region");
    for (const days of [1, 7, 30]) {
      const first = end - days * 288 + 1;
      const expected = { up: 0, down: 0 };
      for (const row of db.prepare(`SELECT result, COUNT(*) AS n FROM checks
        WHERE service='api' AND slot BETWEEN ? AND ? GROUP BY result`).all(first, end)) {
        if (row.result in expected) expected[row.result] = row.n;
      }
      assert.deepEqual(store.counts("api", first, end), expected);
      assert.equal(store.report(end * INTERVAL_MS, days).services.api.observed, expected.up + expected.down);
    }
  }
  const before = store.report(START, 30);
  assert.deepEqual(new MonitorStore(original.sql).report(START, 30), before);
  for (const [query, args, index] of [
    ["SELECT COUNT(*) FROM checks WHERE slot=?", [start], "checks_slot"],
    ["SELECT measured_at FROM checks WHERE measured_at<=? ORDER BY measured_at DESC LIMIT 1", [START], "checks_measured"],
    ["DELETE FROM checks WHERE slot<?", [start], "checks_slot"],
  ]) {
    const plan = db.prepare("EXPLAIN QUERY PLAN " + query).all(...args).map(row => row.detail).join(" ");
    assert.ok(plan.includes(index), plan);
  }
});
