import assert from "node:assert/strict";
import { destinationHealth } from "../../src/lib/destination-health.ts";

const snapshot = {
  project: "p", destination: "d", active: false, circuit_state: "closed",
  queued_count: 0, queued_count_capped: false, consecutive_failures: null,
  dispatch_concurrency: 2, observed_at: "2026-12-01T00:00:00Z",
  circuit_open_until: null, dispatch_blocked_until: null, probe_until: null,
  earliest_queue_availability_at: null, secret: "never relay",
};
const read = patch => destinationHealth({ ...snapshot, ...patch }, "p", "d");
assert.deepEqual(read({}), {
  status: "Paused", circuit: "Closed", queued: "0", failures: null,
  concurrency: 2, cooldownSeconds: 0, times: { Observed: "2026-12-01T00:00:00.000Z" },
});
assert.equal(read({
  queued_count: 10000, queued_count_capped: true,
  earliest_queue_availability_at: snapshot.observed_at,
}).queued, "10000+");
assert.equal(read({ dispatch_blocked_until: "2026-12-01T01:00:02.100+01:00" }).cooldownSeconds, 3);
assert.equal(read({ dispatch_blocked_until: "2026-11-30T23:59:59Z" }).cooldownSeconds, 0);
for (const patch of [
  { dispatch_blocked_until: "invalid" },
  { project: "other" }, { destination: "other" }, { active: 1 },
  { circuit_state: "constructor" }, { dispatch_concurrency: 9 },
  { queued_count: 1 }, { queued_count_capped: true }, { observed_at: null },
  { consecutive_failures: -1 }, { probe_until: "invalid" },
]) assert.equal(read(patch), null);
