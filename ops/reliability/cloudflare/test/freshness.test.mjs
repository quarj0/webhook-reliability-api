import assert from "node:assert/strict";
import { test } from "node:test";
import { schedulerFreshness } from "../freshness.mjs";
test("scheduler liveness rejects absent, stale and future observations", () => {
  const now = Date.now();
  for (const [value, expected] of [[null, false], ["bad", false], [new Date(now + 1).toISOString(), false], [new Date(now - 900001).toISOString(), false], [new Date(now - 900000).toISOString(), true]]) assert.equal(schedulerFreshness({ last_observation_at: value }, now), expected);
});
