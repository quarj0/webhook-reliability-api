import { DurableObject } from "cloudflare:workers";
import { authorized, boundedBody, PROBE_TYPE } from "./receiver-verification.mjs";
import { secureOrigin } from "./probe.mjs";

const encoder = new TextEncoder();
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const pause = milliseconds => new Promise(resolve => setTimeout(resolve, Math.max(0, milliseconds)));

async function json(response) {
  const bytes = await boundedBody(response);
  return bytes === null ? null : JSON.parse(new TextDecoder().decode(bytes));
}

function percentile(values, percent) {
  if (!values.length) return null;
  const ordered = [...values].sort((a, b) => a - b);
  return ordered[Math.max(0, Math.ceil(ordered.length * percent / 100) - 1)];
}

function target(env) {
  const api = secureOrigin(env.API_ORIGIN);
  if (!/^(api-dev\.|api-staging\.)/.test(new URL(api).hostname) || !UUID.test(env.TEST_PROJECT_ID) || !UUID.test(env.DESTINATION_ID)) throw new Error("Invalid staging configuration");
  return { api, receiver: secureOrigin(env.RECEIVER_ORIGIN) };
}

export function validateRun(input) {
  if (!UUID.test(input?.run_id) || !Number.isInteger(input.total) || input.total < 1 || input.total > 400 ||
      !Number.isFinite(input.rate) || input.rate < 1 || input.rate > 50 || input.total / input.rate > 45 ||
      typeof input.api_key !== "string" || !input.api_key.startsWith("whrk_") || input.api_key.length > 255 ||
      typeof input.receipt_token !== "string" || input.receipt_token.length < 32 || input.receipt_token.length > 255) throw new Error("Invalid bounded staging run");
}

async function sample(env, input, index) {
  const { api, receiver } = target(env);
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", encoder.encode(input.run_id + ":" + index)));
  const probe = Array.from(digest.slice(0, 16), value => value.toString(16).padStart(2, "0")).join("");
  let started = Date.now();
  let eventId = null;
  let status = null;
  let admissionMs = null;
  let admissionError = null;
  try {
    // Schedule from actual grants, not missed per-batch deadlines. Delayed
    // batches must not catch up by submitting a burst above the offered rate.
    const gate = env.RATE_GATES.get(env.RATE_GATES.idFromName(input.run_id));
    const permit = await gate.fetch("https://rate.internal/grant", {
      method: "POST", body: JSON.stringify({ rate: input.rate }),
    });
    await permit.body?.cancel();
    if (permit.status !== 200) throw new Error("Invalid rate grant");
    started = Date.now();
    const response = await fetch(api + "/api/v1/events/", {
      method: "POST", redirect: "manual", signal: AbortSignal.timeout(15000),
      headers: { Authorization: "Bearer " + input.api_key, "Content-Type": "application/json",
        "Idempotency-Key": "external-capacity-" + probe, "User-Agent": "Hookstride-Owned-Capacity-Runner/1" },
      body: JSON.stringify({ endpoint: env.DESTINATION_ID, event_type: PROBE_TYPE,
        payload: { probe_id: probe, synthetic: true } }),
    });
    status = response.status;
    if (status !== 200 && status !== 201) { await response.body?.cancel(); return { accepted: false, delivered: false, http_status: status }; }
    const body = await json(response);
    if (UUID.test(body?.id)) eventId = body.id;
    admissionMs = Date.now() - started;
  } catch (error) {
    admissionError = String(error?.message).toLowerCase().includes("subrequest") ? "runner_subrequest_limit"
      : error?.name === "TimeoutError" || error?.name === "AbortError" ? "request_timeout" : "request_error";
  }
  const deadline = Date.now() + 15000;
  for (let poll = 0; poll < 3 && Date.now() < deadline; poll++) {
    try {
      const response = await fetch(receiver + "/receipts/" + probe, {
        redirect: "manual", signal: AbortSignal.timeout(5000),
        headers: { Authorization: "Bearer " + input.receipt_token, "User-Agent": "Hookstride-Owned-Capacity-Runner/1" },
      });
      if (response.status === 200) {
        const body = await json(response);
        if (body?.received === true && body.verified === true && UUID.test(body.event_id) && (!eventId || body.event_id === eventId)) {
          return { accepted: true, delivered: true, admission_ms: admissionMs,
            receipt_elapsed_ms: Date.now() - started, recovered_ack: eventId === null };
        }
        return { accepted: Boolean(eventId), delivered: false, receipt_mismatch: true };
      }
      await response.body?.cancel();
      if (response.status !== 404) break;
    } catch { /* Bounded polling, no response content or exception messages in output. */ }
    await pause(3000);
  }
  return { accepted: Boolean(eventId), delivered: false, ambiguous: !eventId, http_status: status, admission_error: admissionError };
}

export class CapacityRateGate extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    ctx.storage.sql.exec("CREATE TABLE IF NOT EXISTS pacing (id INTEGER PRIMARY KEY, rate REAL NOT NULL, last_grant INTEGER NOT NULL)");
    this.queue = Promise.resolve();
  }

  async fetch(request) {
    const { rate } = await request.json();
    if (!Number.isFinite(rate) || rate < 1 || rate > 50) return new Response("Invalid rate", { status: 400 });
    const grant = this.queue.then(async () => {
      const saved = this.ctx.storage.sql.exec("SELECT rate, last_grant FROM pacing WHERE id=1").toArray()[0];
      if (saved && saved.rate !== rate) return new Response("Rate conflict", { status: 409 });
      if (saved) await pause(Math.ceil(1000 / rate) - (Date.now() - saved.last_grant));
      this.ctx.storage.sql.exec("INSERT OR REPLACE INTO pacing VALUES (1, ?, ?)", rate, Date.now());
      await this.ctx.storage.setAlarm(Date.now() + 86400000);
      return new Response(null, { status: 200 });
    });
    this.queue = grant.then(() => {}, () => {});
    return grant;
  }

  async alarm() { this.ctx.storage.sql.exec("DELETE FROM pacing"); }
}

export class CapacityBatch extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.ctx.storage.sql.exec("CREATE TABLE IF NOT EXISTS result (id INTEGER PRIMARY KEY, json TEXT NOT NULL)");
    this.running = null;
  }

  async fetch(request) {
    const input = await request.json();
    const saved = this.ctx.storage.sql.exec("SELECT json FROM result WHERE id=1").toArray()[0];
    if (saved) {
      const result = JSON.parse(saved.json);
      if (result.total !== input.total || result.rate !== input.rate) return Response.json({ error: "run_conflict" }, { status: 409 });
      return Response.json(result);
    }
    if (!this.running) {
      this.running = this.execute(input);
    }
    const result = await this.running;
    if (result.total !== input.total || result.rate !== input.rate) return Response.json({ error: "run_conflict" }, { status: 409 });
    return Response.json(result);
  }

  async execute(input) {
    const samples = [];
    let next = input.offset;
    const end = Math.min(input.total, input.offset + 10);
    async function run(env) {
      while (next < end) {
        const index = next++;
        await pause(input.started_at + index * 1000 / input.rate - Date.now());
        samples.push(await sample(env, input, index));
      }
    }
    await Promise.all(Array.from({ length: Math.min(5, end - input.offset) }, () => run(this.env)));
    // Persist aggregate evidence only. API keys and receipt tokens remain in memory.
    const result = { samples, started_at: input.started_at, finished_at: Date.now(), total: input.total, rate: input.rate };
    this.ctx.storage.sql.exec("INSERT OR IGNORE INTO result VALUES (1, ?)", JSON.stringify(result));
    await this.ctx.storage.setAlarm(Date.now() + 86400000);
    return result;
  }

  async alarm() { this.ctx.storage.sql.exec("DELETE FROM result"); }
}

export default {
  async fetch(request, env) {
    if (request.method !== "POST" || new URL(request.url).pathname !== "/run") return new Response("Not found", { status: 404 });
    if (!await authorized(request.headers.get("Authorization"), env.RUNNER_TOKEN)) return new Response("Unauthorized", { status: 401 });
    try {
      const bytes = await boundedBody(request);
      if (!bytes) return Response.json({ error: "invalid_size" }, { status: 413 });
      const input = JSON.parse(new TextDecoder().decode(bytes));
      validateRun(input);
      const { api } = target(env);
      const checked = await fetch(api + "/api/v1/project/", { redirect: "manual", signal: AbortSignal.timeout(10000),
        headers: { Authorization: "Bearer " + input.api_key, "User-Agent": "Hookstride-Owned-Capacity-Runner/1" } });
      if (checked.status !== 200 || (await json(checked))?.id !== env.TEST_PROJECT_ID) return Response.json({ error: "project_mismatch" }, { status: 409 });
      const started = Date.now();
      const results = [];
      let nextOffset = 0;
      async function batchLoop() {
        while (nextOffset < input.total) {
          const offset = nextOffset;
          nextOffset += 10;
          const stub = env.BATCHES.get(env.BATCHES.idFromName(input.run_id + ":" + offset));
          results.push(await json(await stub.fetch("https://capacity.internal/run", {
            method: "POST", body: JSON.stringify({ ...input, offset, started_at: started }),
          })));
        }
      }
      // Bound pending rate grants as well as per-request subrequests. Starting
      // every batch at once can overload the single pacing object itself.
      await Promise.all(Array.from({ length: Math.min(6, Math.ceil(input.total / 10)) }, batchLoop));
      const samples = results.flatMap(result => result.samples);
      if (results.some(result => result.error || !Array.isArray(result.samples))) return Response.json({ error: "run_conflict" }, { status: 409 });
      const elapsed = Math.max(1, Math.max(...results.map(result => result.finished_at)) - Math.min(...results.map(result => result.started_at)));
      const confirmed = samples.filter(item => item.delivered).length;
      const failures = {};
      const runnerErrors = {};
      for (const sample of samples) if (sample.http_status && sample.http_status !== 200 && sample.http_status !== 201) failures[sample.http_status] = (failures[sample.http_status] || 0) + 1;
      for (const sample of samples) if (sample.admission_error) runnerErrors[sample.admission_error] = (runnerErrors[sample.admission_error] || 0) + 1;
      return Response.json({ run_id: input.run_id, generated_at: new Date().toISOString(),
        location: "independent-cloudflare-worker", total: input.total, offered_rate_ceiling: input.rate,
        accepted_confirmed: samples.filter(item => item.accepted).length, receipts_verified: confirmed,
        unknown_or_unconfirmed: input.total - confirmed, http_admission_failures: failures, runner_request_errors: runnerErrors,
        elapsed_seconds_including_drain: elapsed / 1000,
        confirmed_per_second_including_drain: Math.round(1000 * confirmed / elapsed * 1000) / 1000,
        admission_ms: { p50: percentile(samples.map(item => item.admission_ms).filter(value => value !== null && value !== undefined), 50),
          p95: percentile(samples.map(item => item.admission_ms).filter(value => value !== null && value !== undefined), 95) },
        receipt_confirmation_ms: { p50: percentile(samples.filter(item => item.delivered).map(item => item.receipt_elapsed_ms), 50),
          p95: percentile(samples.filter(item => item.delivered).map(item => item.receipt_elapsed_ms), 95) },
        notes: "Finite isolated-staging burst. Includes receipt polling and drain; not an SLA or sustained capacity beyond this workload." },
      { headers: { "Cache-Control": "no-store" } });
    } catch (error) {
      const message = String(error?.message).toLowerCase();
      const reason = message.includes("subrequest") ? "runner_subrequest_limit"
        : message.includes("overload") || message.includes("too many requests") ? "runner_object_overload"
        : error?.name === "TimeoutError" || error?.name === "AbortError" ? "runner_timeout"
        : "runner_error";
      return Response.json({ error: "inconclusive_test_run", reason }, { status: 400, headers: { "Cache-Control": "no-store" } });
    }
  },
};
