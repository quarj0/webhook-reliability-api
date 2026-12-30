"use client";

import { useMemo, useRef, useState } from "react";
import { Check, Copy, ShieldCheck, Timer, Terminal } from "lucide-react";

type ToolTab = "hmac" | "backoff" | "snippets";

const DEFAULT_PAYLOAD = JSON.stringify(
  {
    id: "evt_01J9Z8K4M2",
    type: "invoice.paid",
    created_at: "2026-12-21T15:00:00Z",
    data: { amount_cents: 4900, currency: "USD" },
  },
  null,
  2,
);

async function computeHmacHex(secret: string, signingInput: string): Promise<string> {
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey(
    "raw",
    enc.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const sig = await crypto.subtle.sign("HMAC", key, enc.encode(signingInput));
  return Array.from(new Uint8Array(sig))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function clamp(value: string, min: number, max: number, step = 1) {
  return Math.min(max, Math.max(min, Math.round((Number(value) || min) / step) * step));
}

function shellQuote(value: string) {
  return "'" + value.replaceAll("'", "'\\''") + "'";
}

export function WebhookToolsWorkbench() {
  const [tab, setTab] = useState<ToolTab>("hmac");

  // HMAC state
  const [secret, setSecret] = useState("");
  const [timestamp, setTimestamp] = useState("");
  const [payload, setPayload] = useState(DEFAULT_PAYLOAD);
  const [expectedSig, setExpectedSig] = useState("");
  const [computedSig, setComputedSig] = useState("");
  const [verifying, setVerifying] = useState(false);
  const [matches, setMatches] = useState<boolean | null>(null);
  const [verifyError, setVerifyError] = useState("");
  const revision = useRef(0);
  function invalidate() {
    revision.current += 1;
    setComputedSig("");
    setMatches(null);
    setVerifyError("");
  }

  // Backoff state
  const [maxAttempts, setMaxAttempts] = useState(6);
  const [baseDelaySec, setBaseDelaySec] = useState(15);
  const [multiplier, setMultiplier] = useState(2);
  const [capSec, setCapSec] = useState(3600);

  // Snippet state
  const [copied, setCopied] = useState(false);

  const schedule = useMemo(() => {
    return Array.from({ length: maxAttempts }).reduce<
      Array<{ attempt: number; delay: number; cumulative: number }>
    >((rows, _, idx) => {
      const attempt = idx + 1;
      const delay = Math.min(capSec, Math.round(baseDelaySec * multiplier ** idx));
      const cumulative = (rows.at(-1)?.cumulative ?? 0) + delay;
      return [...rows, { attempt, delay, cumulative }];
    }, []);
  }, [maxAttempts, baseDelaySec, multiplier, capSec]);

  async function runVerify() {
    if (verifying) return;
    const current = revision.current;
    setVerifying(true);
    setComputedSig("");
    setMatches(null);
    setVerifyError("");
    const supplied = expectedSig.trim().match(/^(?:v1=|sha256=)?([0-9a-f]{64})$/i);
    try {
      if (!secret || !/^\d{1,12}$/.test(timestamp.trim()) || !supplied) {
        throw new Error("Enter a disposable secret, a Unix timestamp, and the received digest.");
      }
      const input = timestamp.trim() + "." + payload;
      const digest = await computeHmacHex(secret, input);
      const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["verify"]);
      const bytes = Uint8Array.from(supplied[1].match(/.{2}/g)!, byte => Number.parseInt(byte, 16));
      const verified = await crypto.subtle.verify("HMAC", key, bytes, new TextEncoder().encode(input));
      if (current !== revision.current) return;
      setComputedSig(digest);
      setMatches(verified);
    } catch (error) {
      if (current === revision.current) setVerifyError(error instanceof Error ? error.message : "Unable to verify digest.");
    } finally {
      setVerifying(false);
    }
  }

  const curlSnippet = useMemo(() => {
    try { JSON.parse(payload); } catch { return ""; }
    const body = '{"endpoint":"DESTINATION_UUID","event_type":"invoice.paid","payload":' + payload.trim() + '}';
    return [
      "curl -X POST 'https://api.hookstride.com/api/v2/events/'",
      "  -H 'Authorization: Bearer <PROJECT_KEY>'",
      "  -H 'Content-Type: application/json'",
      "  -H 'Idempotency-Key: REPLACE_WITH_STABLE_EVENT_KEY'",
      "  -d " + shellQuote(body),
    ].join(" " + String.fromCharCode(92) + "\n");
  }, [payload]);

  async function copySnippet() {
    if (!curlSnippet) return;
    await navigator.clipboard.writeText(curlSnippet);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1800);
  }

  return (
    <div className="space-y-6">
      <div
        role="tablist"
        aria-label="Developer webhook tools"
        className="inline-flex flex-wrap gap-1.5 rounded-xl border border-zinc-800 bg-[#111114] p-1.5"
      >
        <button
          type="button"
          role="tab"
          aria-selected={tab === "hmac"}
          onClick={() => setTab("hmac")}
          className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-xs font-medium transition-colors cursor-pointer ${
            tab === "hmac"
              ? "bg-orange-500 text-white"
              : "text-zinc-400 hover:text-zinc-100"
          }`}
        >
          <ShieldCheck className="h-3.5 w-3.5" />
          HMAC-SHA256 Verifier
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "backoff"}
          onClick={() => setTab("backoff")}
          className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-xs font-medium transition-colors cursor-pointer ${
            tab === "backoff"
              ? "bg-orange-500 text-white"
              : "text-zinc-400 hover:text-zinc-100"
          }`}
        >
          <Timer className="h-3.5 w-3.5" />
          Retry &amp; DLQ Schedule
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "snippets"}
          onClick={() => setTab("snippets")}
          className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-xs font-medium transition-colors cursor-pointer ${
            tab === "snippets"
              ? "bg-orange-500 text-white"
              : "text-zinc-400 hover:text-zinc-100"
          }`}
        >
          <Terminal className="h-3.5 w-3.5" />
          Request Builder
        </button>
      </div>

      {tab === "hmac" && (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          <div className="space-y-4 rounded-2xl border border-zinc-800 bg-[#111114] p-6 lg:col-span-7">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <label className="block space-y-1.5 text-xs text-zinc-300">
                <span className="font-mono text-zinc-400">Signing secret</span>
                <input
                  type="password"
                  maxLength={4096}
                  autoComplete="off"
                  value={secret}
                  onChange={(e) => { setSecret(e.target.value); invalidate(); }}
                  className="w-full rounded-xl border border-zinc-800 bg-[#09090b] px-3 py-2.5 font-mono text-xs text-zinc-100 focus:border-orange-500 focus:outline-none"
                />
              </label>
              <label className="block space-y-1.5 text-xs text-zinc-300">
                <span className="font-mono text-zinc-400">
                  Unix timestamp (seconds)
                </span>
                <input
                  type="text"
                  value={timestamp}
                  onChange={(e) => { setTimestamp(e.target.value); invalidate(); }}
                  placeholder="1766332800"
                  className="w-full rounded-xl border border-zinc-800 bg-[#09090b] px-3 py-2.5 font-mono text-xs text-zinc-100 focus:border-orange-500 focus:outline-none"
                />
              </label>
            </div>

            <label className="block space-y-1.5 text-xs text-zinc-300">
              <span className="font-mono text-zinc-400">Raw JSON body</span>
              <textarea
                rows={8}
                maxLength={1000000}
                value={payload}
                onChange={(e) => { setPayload(e.target.value); invalidate(); }}
                className="w-full rounded-xl border border-zinc-800 bg-[#09090b] p-3 font-mono text-xs text-zinc-100 focus:border-orange-500 focus:outline-none"
              />
            </label>

            <label className="block space-y-1.5 text-xs text-zinc-300">
              <span className="font-mono text-zinc-400">
                Received signature (v1=… or hexadecimal digest)
              </span>
              <input
                type="text"
                value={expectedSig}
                onChange={(e) => { setExpectedSig(e.target.value); invalidate(); }}
                placeholder="Paste header digest to compare"
                className="w-full rounded-xl border border-zinc-800 bg-[#09090b] px-3 py-2.5 font-mono text-xs text-zinc-100 focus:border-orange-500 focus:outline-none"
              />
            </label>

            <button
              type="button"
              disabled={verifying}
              onClick={() => void runVerify()}
              className="rounded-xl bg-orange-500 px-4 py-2.5 text-sm font-medium text-white transition-colors hover:bg-orange-400 disabled:opacity-50 cursor-pointer"
            >
              {verifying ? "Computing…" : "Compute & compare digest"}
            </button>
          </div>

          <div className="space-y-4 rounded-2xl border border-zinc-800 bg-[#111114] p-6 lg:col-span-5">
            <div className="font-mono text-[11px] uppercase tracking-wider text-orange-400">
              Local Web Crypto result
            </div>
            <p className="text-xs leading-relaxed text-zinc-400">
              Runs in your browser. Digest matching does not check timestamp freshness or authenticate a live event. Never use production secrets.
            </p>
            <div className="rounded-xl border border-zinc-800 bg-[#09090b] p-4">
              <div className="font-mono text-[10px] uppercase text-zinc-500">
                Computed HMAC-SHA256
              </div>
              <div className="mt-1.5 break-all font-mono text-xs text-zinc-100">
                {computedSig || "Run comparison to generate digest"}
              </div>
            </div>
            {verifyError && <p role="alert" className="text-xs text-rose-300">{verifyError}</p>}
            {matches !== null && (
              <div
                className={`rounded-xl border p-3.5 font-mono text-xs ${
                  matches
                    ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-200"
                    : "border-rose-500/40 bg-rose-500/10 text-rose-200"
                }`}
              >
                {matches
                  ? "MATCH · digest matches supplied inputs."
                  : "MISMATCH — check raw body whitespace, timestamp, or secret."}
              </div>
            )}
          </div>
        </div>
      )}

      {tab === "backoff" && (
        <div className="space-y-6 rounded-2xl border border-zinc-800 bg-[#111114] p-6">
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
            <label className="space-y-1.5 text-xs text-zinc-300">
              <span className="font-mono text-zinc-400">Max attempts</span>
              <input
                type="number"
                min={1}
                max={15}
                value={maxAttempts}
                onChange={(e) => setMaxAttempts(clamp(e.target.value, 1, 15))}
                className="w-full rounded-xl border border-zinc-800 bg-[#09090b] px-3 py-2 font-mono text-sm text-zinc-100"
              />
            </label>
            <label className="space-y-1.5 text-xs text-zinc-300">
              <span className="font-mono text-zinc-400">Base delay (s)</span>
              <input
                type="number"
                min={1}
                max={600}
                value={baseDelaySec}
                onChange={(e) => setBaseDelaySec(clamp(e.target.value, 1, 600))}
                className="w-full rounded-xl border border-zinc-800 bg-[#09090b] px-3 py-2 font-mono text-sm text-zinc-100"
              />
            </label>
            <label className="space-y-1.5 text-xs text-zinc-300">
              <span className="font-mono text-zinc-400">Multiplier</span>
              <input
                type="number"
                step="0.5"
                min={1}
                max={5}
                value={multiplier}
                onChange={(e) => setMultiplier(clamp(e.target.value, 1, 5, 0.5))}
                className="w-full rounded-xl border border-zinc-800 bg-[#09090b] px-3 py-2 font-mono text-sm text-zinc-100"
              />
            </label>
            <label className="space-y-1.5 text-xs text-zinc-300">
              <span className="font-mono text-zinc-400">Cap (s)</span>
              <input
                type="number"
                min={30}
                max={86400}
                value={capSec}
                onChange={(e) => setCapSec(clamp(e.target.value, 30, 86400))}
                className="w-full rounded-xl border border-zinc-800 bg-[#09090b] px-3 py-2 font-mono text-sm text-zinc-100"
              />
            </label>
          </div>

          <p className="text-xs text-zinc-400">Illustrative backoff, not the configured Hookstride retry schedule.</p>
          <div className="overflow-x-auto rounded-xl border border-zinc-800">
            <table className="w-full text-left font-mono text-xs">
              <thead className="border-b border-zinc-800 bg-[#09090b] text-zinc-400">
                <tr>
                  <th className="px-4 py-3">Attempt</th>
                  <th className="px-4 py-3">Delay</th>
                  <th className="px-4 py-3">Cumulative offset</th>
                  <th className="px-4 py-3">Outcome after failure</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-800/70 text-zinc-200">
                {schedule.map((row) => (
                  <tr key={row.attempt}>
                    <td className="px-4 py-2.5">#{row.attempt}</td>
                    <td className="px-4 py-2.5 text-orange-300">{row.delay}s</td>
                    <td className="px-4 py-2.5">{row.cumulative}s</td>
                    <td className="px-4 py-2.5 text-zinc-400">
                      {row.attempt === maxAttempts ? "Move to DLQ for replay" : "Retry queued"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === "snippets" && (
        <div className="rounded-2xl border border-zinc-800 bg-[#111114] p-6">
          <div className="mb-3 flex items-center justify-between gap-4">
            <span className="font-mono text-xs text-zinc-400">
              POST /api/v2/events/ · Replace placeholders and verify your API version
            </span>
            <button
              type="button"
              onClick={() => void copySnippet()}
              disabled={!curlSnippet}
              className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-[#09090b] px-3 py-1.5 font-mono text-xs text-zinc-200 hover:border-indigo-500 cursor-pointer"
            >
              {copied ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
              {copied ? "Copied" : "Copy cURL"}
            </button>
          </div>
          <pre className="overflow-x-auto rounded-xl border border-zinc-800 bg-[#09090b] p-4 font-mono text-xs leading-relaxed text-zinc-200">
            <code>{curlSnippet || "Enter valid JSON in the Raw JSON body field."}</code>
          </pre>
        </div>
      )}
    </div>
  );
}
