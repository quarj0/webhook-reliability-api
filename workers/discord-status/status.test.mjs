import assert from "node:assert/strict";
import { test } from "node:test";
import { FEED, makeNotice, parseStatus, pollStatus } from "./status.mjs";

const HOOK = "https://discord.com/api/webhooks/1/offline-test-token";
const resource = { id: "7", type: "status_page_resource" };

function feed(state, component = state) {
  return {
    data: { id: "273265", type: "status_page", attributes: { aggregate_state: state },
      relationships: { resources: { data: [resource] } } },
    included: [
      { ...resource, attributes: { public_name: "Production API", status: component } },
      { type: "status_report", attributes: { aggregate_state: "downtime" } },
    ],
  };
}

function simulated() {
  let saved;
  let feedResult = feed("operational");
  let delivery = 200;
  const sent = [];
  const storage = { async get() { return saved; }, async put(_, value) { saved = value; } };
  const fetcher = async (url, init) => {
    assert.equal(init.redirect, "error");
    if (url === FEED) {
      if (feedResult instanceof Error) throw feedResult;
      if (feedResult instanceof Response) return feedResult;
      // The live endpoint may serve valid JSON as text/html.
      return new Response(JSON.stringify(feedResult), { headers: { "content-type": "text/html" } });
    }
    assert.equal(url, HOOK + "?wait=true");
    assert.equal(init.method, "POST");
    assert.ok(saved);
    sent.push(JSON.parse(init.body));
    if (delivery instanceof Error) throw delivery;
    return new Response(null, { status: delivery });
  };
  return {
    sent, value: () => saved,
    set: (input) => { feedResult = input; },
    delivery: (input) => { delivery = input; },
    poll: (scheduledTime, webhook = HOOK) => pollStatus({ scheduledTime, storage, webhook, fetcher }),
  };
}

test("silent baseline and one post for each real state transition", async () => {
  const sim = simulated();
  assert.equal(await sim.poll(1), "baseline");
  assert.equal(await sim.poll(2), "unchanged");
  for (const [i, state] of ["degraded", "downtime", "maintenance", "operational"].entries()) {
    sim.set(feed(state));
    assert.equal(await sim.poll(3 + i * 3), "announced");
    assert.equal(await sim.poll(3 + i * 3), "old_tick");
    assert.equal(await sim.poll(4 + i * 3), "unchanged");
  }
  assert.deepEqual(sim.sent.map((p) => p.embeds[0].title), [
    "Hookstride: Degraded performance", "Hookstride: Service outage",
    "Hookstride: Maintenance", "Hookstride: Service recovered",
  ]);
  assert.deepEqual(sim.sent[0].allowed_mentions, { parse: [] });
  assert.match(sim.sent[0].embeds[0].fields[0].value, /Production API/);
  assert.equal(sim.sent[0].embeds[0].url, "https://status.hookstride.com/");
});

test("a same-aggregate component change notifies; missing, stale or unknown components do not", () => {
  const original = parseStatus(feed("degraded"));
  const recovery = parseStatus(feed("degraded", "operational"));
  assert.match(makeNotice(original, recovery).embeds[0].fields[0].value, /Operational/);
  const stale = feed("degraded", "operational");
  stale.included[0].attributes.status_not_updated_since = "2026-12-01T13:00:00Z";
  assert.equal(makeNotice(original, parseStatus(stale)), null);
  assert.equal(makeNotice(original, parseStatus(feed("degraded", "not_monitored"))), null);
});

test("outages and recovery are not inferred from failed or malformed polls", async () => {
  const sim = simulated();
  sim.set(feed("downtime"));
  assert.equal(await sim.poll(10), "baseline");
  const previous = sim.value();
  for (const invalid of [
    new Response("Service Unavailable", { status: 503 }),
    new Response("<html>invalid response</html>"),
    new Response("x".repeat(525_000)),
    new Error("timeout"),
    { data: { type: "status_page", id: "other-tenant", attributes: { aggregate_state: "operational" } } },
    feed("unknown"),
  ]) {
    sim.set(invalid);
    assert.equal(await sim.poll(11), "poll_failed");
    assert.equal(sim.value(), previous);
    assert.equal(sim.sent.length, 0);
  }
  sim.set(feed("operational"));
  assert.equal(await sim.poll(12), "announced");
  assert.match(sim.sent[0].embeds[0].title, /recovered/);
});

test("ambiguous Discord failures do not post the same transition twice", async () => {
  const sim = simulated();
  await sim.poll(1);
  sim.set(feed("downtime"));
  sim.delivery(new Error("timeout"));
  assert.equal(await sim.poll(2), "discord_failed");
  assert.equal(await sim.poll(2), "old_tick");
  assert.equal(await sim.poll(3), "unchanged");
  assert.equal(sim.sent.length, 1);
  sim.set(feed("operational"));
  sim.delivery(200);
  assert.equal(await sim.poll(4), "announced");
  assert.equal(sim.sent.length, 2);
});

test("missing or invalid webhook never polls or writes", async () => {
  const sim = simulated();
  assert.equal(await sim.poll(1, ""), "webhook_unconfigured");
  assert.equal(await sim.poll(2, HOOK + "?thread_id=1"), "webhook_unconfigured");
  assert.equal(sim.value(), undefined);
});
