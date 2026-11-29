import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const source = readFileSync(new URL("./public/app.mjs", import.meta.url), "utf8");
const html = readFileSync(new URL("./public/index.html", import.meta.url), "utf8");
class Node {
  constructor() { this.children = []; this.dataset = {}; this.attrs = new Map(); this.listeners = {}; this.textContent = ""; this.hidden = false; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; this.textContent = ""; }
  setAttribute(key, value) { this.attrs.set(key, value); }
  getAttribute(key) { return this.attrs.get(key); }
  removeAttribute(key) { this.attrs.delete(key); }
  toggleAttribute(key, enabled) { if (enabled) this.attrs.set(key, ""); else this.attrs.delete(key); }
  addEventListener(key, handler) { this.listeners[key] = handler; }
  closest() { return this; }
  querySelectorAll(tag) { return this.children.flatMap(child => [...(child.tag === tag ? [child] : []), ...child.querySelectorAll(tag)]); }
  querySelector(tag) { return this.querySelectorAll(tag)[0]; }
}
const analytics = {
  as_of: "2026-11-29T10:00:00Z", start: "2026-11-29T00:00:00Z", days: 7,
  test_workspaces_excluded: 0, retention_days: 30,
  delivery: { accepted: 1, delivered: 1, failed: 0, recovered: 0, waiting: 0, success_rate: 100,
    daily: [{date:"2026-11-29",accepted:1,delivered:1,failed:0,recovered:0}],
    queue: { due: 0, scheduled: 0, delivering: 0, expired: 0, oldest_due_seconds: null } },
  growth: { signups: 0, new_workspaces: 0, active_workspaces: 1, activated_workspaces: 0 },
  billing: { charges_minor: 0, refunds_minor: 0, refunds_for_review: 0, team_expiring: 0, flex_remaining: 0 },
  support: { open: 0, urgent: 0 },
};
const health = { as_of: analytics.as_of, service: {state:"operational",checks:{database:true,cache:true,delivery_pipeline:true}},
  backup: {state:"verified",verified_at:analytics.as_of} };
const settle = () => new Promise(resolve => setImmediate(resolve));

function start() {
  const nodes = Object.fromEntries([...html.matchAll(/\bid="([^"]+)"/g)].map(match => [match[1], new Node()]));
  nodes.report.hidden = nodes["health-report"].hidden = true;
  const periods = ["1","7","30"].map(days => Object.assign(new Node(), {dataset:{days}}));
  const calls = [];
  const responses = { report: Response.json(analytics), health: Response.json(health) };
  const document = {
    getElementById: id => nodes[id],
    querySelectorAll: () => periods,
    createElement: tag => Object.assign(new Node(), {tag}),
    addEventListener() {},
    hidden: false,
  };
  vm.runInNewContext(source, {
    document, Intl, Date, AbortController, setTimeout, clearTimeout,
    fetch: async url => { calls.push(url); const key = url === "/api/health" ? "health" : "report"; return responses[key]; },
  });
  return { nodes, responses, calls };
}
test("health refresh does not rerun historical analytics and a transient report failure preserves the snapshot", async () => {
  const {nodes,responses,calls} = start();
  await settle();
  assert.equal(nodes.report.hidden,false);
  assert.equal(nodes["health-report"].hidden,false);
  responses.health = Response.json(health);
  await nodes["health-refresh"].listeners.click();
  assert.equal(calls.filter(url => url.startsWith("/api/overview")).length,1);
  responses.report = new Response(null,{status:503});
  await nodes.refresh.listeners.click();
  assert.equal(nodes.report.hidden,false);
  assert.match(nodes.message.textContent,/stale data/);
  assert.equal(nodes["health-report"].hidden,false);
});
test("authorization rejection clears both reports and disables actions", async () => {
  const {nodes,responses} = start();
  await settle();
  responses.health = new Response(null,{status:403});
  await nodes["health-refresh"].listeners.click();
  assert.equal(nodes.report.hidden,true);
  assert.equal(nodes["health-report"].hidden,true);
  assert.equal(nodes["delivery-kpis"].children.length,0);
  assert.equal(nodes["service-kpis"].children.length,0);
  assert.equal(nodes.export.disabled,true);
});
