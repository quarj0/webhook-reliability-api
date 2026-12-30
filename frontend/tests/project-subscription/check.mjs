import assert from "node:assert/strict";
import { subscriptionSummary } from "../../src/lib/project-subscription.ts";

const data = {
  plan_code: "team", status: "past_due", current_period_end: null,
  external_customer_id: "private",
};
assert.deepEqual(subscriptionSummary(data), {
  plan: "team", status: "Past due", periodEnd: null,
});
assert.equal(subscriptionSummary({
  ...data, current_period_end: "2026-12-25T10:00:00+02:00",
}).periodEnd, "2026-12-25T08:00:00.000Z");
for (const patch of [
  { status: "constructor" }, { plan_code: "" }, { current_period_end: "invalid" },
]) assert.equal(subscriptionSummary({ ...data, ...patch }), null);
