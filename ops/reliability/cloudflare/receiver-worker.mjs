import { DurableObject } from "cloudflare:workers";
import { authorized, boundedBody, verifyDelivery } from "./receiver-verification.mjs";

function json(value, status = 200, extra = {}) {
  return Response.json(value, { status, headers: { "Cache-Control": "no-store", ...extra } });
}

export class SyntheticReceiver extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    ctx.storage.sql.exec(`CREATE TABLE IF NOT EXISTS attempts (
      event_id TEXT NOT NULL, probe_id TEXT NOT NULL, sequence INTEGER NOT NULL,
      received_at INTEGER NOT NULL, PRIMARY KEY(event_id, sequence)
    )`);
    ctx.storage.sql.exec(`CREATE TABLE IF NOT EXISTS receipts (
      probe_id TEXT PRIMARY KEY, event_id TEXT UNIQUE NOT NULL, received_at INTEGER NOT NULL
    )`);
    ctx.storage.sql.exec("CREATE INDEX IF NOT EXISTS attempt_expiry ON attempts(received_at)");
    ctx.storage.sql.exec("CREATE INDEX IF NOT EXISTS receipt_expiry ON receipts(received_at)");
  }

  rows(query, ...args) { return this.ctx.storage.sql.exec(query, ...args).toArray(); }

  async fetch(request) {
    const url = new URL(request.url);
    if (request.method === "GET") {
      if (url.pathname === "/summary") {
        const receipts = this.rows("SELECT COUNT(*) AS count, MAX(received_at) AS latest FROM receipts")[0];
        const attempts = this.rows("SELECT COUNT(*) AS count FROM attempts")[0].count;
        return json({ verified_receipts: receipts.count, verified_attempts: attempts,
          latest_received_at: receipts.latest === null ? null : new Date(receipts.latest).toISOString() });
      }
      const row = this.rows("SELECT event_id FROM receipts WHERE probe_id=?", url.pathname.slice(1))[0];
      if (!row) return json({ received: false }, 404);
      const attempts = this.rows("SELECT COUNT(*) AS n FROM attempts WHERE event_id=?", row.event_id)[0].n;
      return json({ received: true, event_id: row.event_id, verified: true, attempts });
    }
    const input = await request.json();
    return this.ctx.storage.transactionSync(() => {
      const cutoff = Date.now() - 7 * 86_400_000;
      this.ctx.storage.sql.exec("DELETE FROM attempts WHERE received_at < ?", cutoff);
      this.ctx.storage.sql.exec("DELETE FROM receipts WHERE received_at < ?", cutoff);
      const collision = this.rows("SELECT event_id, probe_id FROM receipts WHERE probe_id=? OR event_id=?", input.probe_id, input.event_id)[0];
      if (collision && (collision.event_id !== input.event_id || collision.probe_id !== input.probe_id)) return json({ error: "receipt_conflict" }, 409);
      const sequence = this.rows("SELECT COUNT(*) AS n FROM attempts WHERE event_id=?", input.event_id)[0].n + 1;
      this.ctx.storage.sql.exec("INSERT INTO attempts VALUES (?, ?, ?, ?)", input.event_id, input.probe_id, sequence, Date.now());
      if (input.scenario === "permanent_failure") return json({ error: "synthetic_rejection" }, 400);
      if (!collision && sequence === 1 && input.scenario !== "success") {
        return json({ error: "synthetic_transient_failure" }, input.scenario === "rate_limit_once" ? 429 : 503, { "Retry-After": "2" });
      }
      this.ctx.storage.sql.exec("INSERT OR IGNORE INTO receipts VALUES (?, ?, ?)", input.probe_id, input.event_id, Date.now());
      return json({ received: true });
    });
  }
}

export default {
  async fetch(request, env) {
    if (!env.SIGNING_SECRET || !env.RECEIPT_TOKEN) return json({ error: "receiver_not_configured" }, 503);
    const url = new URL(request.url);
    const stub = env.RECEIVER.get(env.RECEIVER.idFromName("isolated-synthetic-receiver-v1"));
    if (url.pathname === "/summary" && request.method === "GET") {
      if (!await authorized(request.headers.get("Authorization"), env.RECEIPT_TOKEN)) return json({ error: "unauthorized" }, 401);
      return stub.fetch("https://receiver.internal/summary");
    }
    const receipt = /^\/receipts\/([0-9a-f]{32})$/.exec(url.pathname);
    if (receipt && request.method === "GET") {
      if (!await authorized(request.headers.get("Authorization"), env.RECEIPT_TOKEN)) return json({ error: "unauthorized" }, 401);
      return stub.fetch("https://receiver.internal/" + receipt[1]);
    }
    if (url.pathname !== "/hookstride" || request.method !== "POST") return json({ error: "not_found" }, 404);
    if ((request.headers.get("Content-Type") || "").split(";", 1)[0].trim().toLowerCase() !== "application/json") return json({ error: "json_required" }, 415);
    const bytes = await boundedBody(request);
    if (bytes === null) return json({ error: "invalid_size" }, 413);
    const verified = await verifyDelivery(env.SIGNING_SECRET, request.headers, bytes);
    if (!verified) return json({ error: "invalid_signature_or_probe" }, 401);
    return stub.fetch("https://receiver.internal/record", { method: "POST", body: JSON.stringify(verified) });
  },
};
