import assert from "node:assert/strict";
import { test } from "node:test";
import { simulateSandboxAutoReplay } from "../../src/components/dashboard-sandbox/sandbox-auto-replay.js";

const START = Date.parse("2026-12-16T10:00:00Z");
const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const seed = {
  id: "evt_test_first", projectId: "project-a", destinationId: "destination-a",
  status: "Failed / DLQ", httpCode: 503, timestamp: new Date(START).toISOString(),
  attempts: [{ attempt: 1, status: 503 }],
};

function destination(policy = {}, fields = {}) {
  return {
    id: "destination-a", projectId: "project-a", status: "Active",
    autoReplay: { enabled: true, mode: "on-recovery", maxAttempts: 3, windowHours: 24, ...policy },
    ...fields,
  };
}

function run(options = {}) {
  return simulateSandboxAutoReplay({
    events: [seed], destinations: [destination()], projectId: "project-a", planId: "team",
    trigger: "on-recovery", outcomes: { "destination-a": 200 }, now: START + MINUTE,
    ...options,
  });
}

test("an explicit 2xx recovery simulates an attempt without replacing the original event", () => {
  const before = structuredClone(seed);
  const recovery = run({ outcomes: { "destination-a": 204 }, destinations: [destination({}, { status: "Degraded" })] });
  assert.equal(recovery.attempts, 1);
  assert.equal(recovery.events[0].id, seed.id);
  assert.equal(recovery.events[0].status, "Delivered");
  assert.equal(recovery.events[0].httpCode, 204);
  assert.equal(recovery.events[0].attempts[1].kind, "auto-replay");
  assert.match(recovery.events[0].attempts[1].note, /No request was sent/);
  assert.deepEqual(seed, before);
  assert.equal(run({ events: recovery.events }).attempts, 0);
  assert.equal(run({ outcomes: { "destination-a": 503 } }).attempts, 0);
  assert.equal(run({ outcomes: {} }).attempts, 0);
});

test("scheduled replay waits for raised local time, appends failures, and backs off between attempts", () => {
  const options = { trigger: "scheduled", planId: "flex", destinations: [destination({ mode: "scheduled" })] };
  assert.equal(run({ ...options, now: START + MINUTE - 1 }).attempts, 0);
  const result = run({ ...options, outcomes: { "destination-a": 502 } });
  assert.equal(result.attempts, 1);
  assert.equal(result.events[0].status, "Failed / DLQ");
  assert.equal(result.events[0].attempts.at(-1).status, 502);
  assert.equal(run({ ...options, events: result.events, now: START + 3 * MINUTE - 1 }).attempts, 0);
  const retry = run({ ...options, events: result.events, now: START + 3 * MINUTE });
  assert.equal(retry.attempts, 1);
  assert.equal(retry.events[0].status, "Delivered");
  assert.equal(retry.events[0].attempts.length, 3);
});

test("caps automatic attempts and expires from the original failure, not the latest sweep", () => {
  const options = { trigger: "scheduled", destinations: [destination({ mode: "scheduled" })] };
  let events = [seed];
  for (const hour of [1, 2, 3]) {
    const result = run({ ...options, events, outcomes: { "destination-a": 503 }, now: START + hour * HOUR });
    assert.equal(result.attempts, 1);
    events = result.events;
  }
  assert.equal(run({ ...options, events, now: START + 4 * HOUR }).attempts, 0);
  const first = run({ ...options, outcomes: { "destination-a": 503 }, now: START + 23 * HOUR });
  assert.equal(first.attempts, 1);
  assert.equal(run({ ...options, events: first.events, now: START + 24 * HOUR }).attempts, 0);
  assert.equal(run({ now: START + 24 * HOUR }).attempts, 0);
});

test("ignores Free, nonterminal, non-5xx, disabled, paused, foreign, and unconfigured records", () => {
  const noReplay = [
    { planId: "free" },
    { projectId: "project-b" },
    { events: [{ ...seed, projectId: "project-b" }] },
    { events: [{ ...seed, status: "Retrying" }] },
    { events: [{ ...seed, httpCode: 429 }] },
    { events: [{ ...seed, httpCode: 401 }] },
    { destinations: [destination({ enabled: false })] },
    { destinations: [destination({ maxAttempts: 99 })] },
    { destinations: [destination({ mode: "scheduled" })] },
    { destinations: [destination({}, { projectId: "project-b" })] },
    { destinations: [destination({}, { status: "Paused" })] },
    { destinations: [] },
    { outcomes: { "different-destination": 200 } },
    { now: START - 1 },
  ];
  for (const options of noReplay) assert.equal(run(options).attempts, 0, JSON.stringify(options));
});
