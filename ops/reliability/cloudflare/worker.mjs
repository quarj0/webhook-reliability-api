import { DurableObject } from "cloudflare:workers";
import { INTERVAL_MS, MonitorStore, SERVICES } from "./store.mjs";
import { schedulerFreshness } from "./freshness.mjs";
import { probe, secureOrigin } from "./probe.mjs";

function monitor(env) {
  return env.MONITOR.get(env.MONITOR.idFromName("hookstride-public-health-v1"), { locationHint: "weur" });
}

export class ReliabilityMonitor extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.store = new MonitorStore(ctx.storage.sql);
    this.collecting = null;
    ctx.blockConcurrencyWhile(async () => {
      if (await ctx.storage.getAlarm() === null) {
        await ctx.storage.setAlarm((Math.floor(Date.now() / INTERVAL_MS) + 1) * INTERVAL_MS);
      }
    });
  }

  async collect() {
    if (this.collecting) return this.collecting;
    this.collecting = this.collectOnce();
    try { await this.collecting; } finally { this.collecting = null; }
  }

  async collectOnce() {
    const now = Date.now();
    const next = (Math.floor(now / INTERVAL_MS) + 1) * INTERVAL_MS;
    // Persist the next alarm before outbound I/O; a crash cannot silently end scheduling.
    await this.ctx.storage.setAlarm(next);
    if (this.store.hasSlot(Math.floor(now / INTERVAL_MS))) return;
    const frontend = secureOrigin(this.env.FRONTEND_ORIGIN);
    const api = secureOrigin(this.env.API_ORIGIN);
    const targets = [[frontend + "/", null], [api + "/health/", "ok"],
      [api + "/ready/", "ready"], [api + "/status/", "operational"]];
    const results = await Promise.all(targets.map(([url, expected]) => probe(url, expected)));
    this.ctx.storage.transactionSync(() => {
      results.forEach((item, index) => this.store.record(SERVICES[index], item.result, item.reason, now, this.env.PROBE_REGION));
      this.store.prune(now);
    });
  }

  async alarm() { await this.collect(); }

  async fetch(request) {
    const url = new URL(request.url);
    if (request.method === "POST" && url.pathname === "/collect") {
      await this.collect();
      return Response.json({ scheduled: true });
    }
    const days = Number(url.searchParams.get("days") || 30);
    return Response.json(this.store.report(Date.now(), days));
  }
}

export default {
  async scheduled(_event, env, ctx) {
    ctx.waitUntil(monitor(env).fetch("https://monitor.internal/collect", { method: "POST" }));
  },
  async fetch(request, env) {
    const url = new URL(request.url);
    const match = /^\/reports\/(1|7|30)\.json$/.exec(url.pathname);
    if (!["GET", "HEAD"].includes(request.method)) return new Response("Method not allowed", { status: 405 });
    if (url.pathname !== "/report.json" && url.pathname !== "/fresh" && !match) return new Response("Not found", { status: 404 });
    const days = match ? Number(match[1]) : 30;
    const response = await monitor(env).fetch(`https://monitor.internal/report?days=${days}`);
    if (url.pathname === "/fresh") {
      const report = await response.json();
      const fresh = schedulerFreshness(report);
      return new Response(request.method === "HEAD" ? null : JSON.stringify({
        status: fresh ? "ok" : "stale", last_observation_at: report.last_observation_at,
      }), { status: fresh ? 200 : 503, headers: {
        "Content-Type": "application/json", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
      } });
    }
    const headers = new Headers(response.headers);
    headers.set("Cache-Control", "public, max-age=30");
    headers.set("X-Content-Type-Options", "nosniff");
    return new Response(request.method === "HEAD" ? null : response.body, { status: response.status, headers });
  },
};
