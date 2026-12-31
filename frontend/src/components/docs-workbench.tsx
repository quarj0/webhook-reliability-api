"use client";

import { useEffect, useState } from "react";
import {
  Check,
  Copy,
  KeyRound,
  Play,
  RotateCcw,
  Send,
  ShieldCheck,
  Terminal,
} from "lucide-react";

type WorkbenchTab = "send" | "verify" | "replay";
type CodeLang = "curl" | "go" | "python" | "ts";

const RETRY_STEPS = [
  {
    step: 0,
    label: "Attempt 1",
    delay: "0s",
    status: "502 Bad Gateway",
    state: "failed",
  },
  {
    step: 1,
    label: "Retry 1",
    delay: "30s",
    status: "504 Timeout",
    state: "failed",
  },
  {
    step: 2,
    label: "Retry 2",
    delay: "2m",
    status: "502 Bad Gateway",
    state: "failed",
  },
  {
    step: 3,
    label: "Retry 3",
    delay: "10m",
    status: "429 Rate Limited",
    state: "failed",
  },
  {
    step: 4,
    label: "Retry 4",
    delay: "1h",
    status: "500 Server Error",
    state: "failed",
  },
  {
    step: 5,
    label: "Retry 5",
    delay: "6h",
    status: "Terminal failure (DLQ)",
    state: "dlq",
  },
] as const;

async function computeHmacSha256Hex(
  secret: string,
  message: string,
): Promise<string> {
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey(
    "raw",
    enc.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const sig = await crypto.subtle.sign("HMAC", key, enc.encode(message));
  return Array.from(new Uint8Array(sig))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

export function DocsWorkbench({ baseUrl }: { baseUrl: string }) {
  const [tab, setTab] = useState<WorkbenchTab>("send");

  // Send builder state
  const [lang, setLang] = useState<CodeLang>("curl");
  const [eventType, setEventType] = useState("invoice.paid");
  const [idempotencyKey, setIdempotencyKey] = useState("inv_2026_0001");
  const [copied, setCopied] = useState(false);
  const safeEvent = /^[A-Za-z0-9_.:-]{1,160}$/.test(eventType);
  const safeKey = /^[A-Za-z0-9_.:-]{1,128}$/.test(idempotencyKey);
  const targetOrigin = (() => {
    try {
      const url = new URL(baseUrl);
      const deployed =
        url.protocol === "https:" &&
        ["api.hookstride.com", "api-dev.hookstride.com"].includes(url.host);
      const local =
        ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname) &&
        ["http:", "https:"].includes(url.protocol);
      return (deployed || local) && url.origin === baseUrl ? url.origin : null;
    } catch {
      return null;
    }
  })();
  const canCopyRequest = !!targetOrigin && safeEvent && safeKey;

  // HMAC verifier state
  const [secret, setSecret] = useState("whsec_demo_9f8a7b6c5d4e");
  const [timestamp, setTimestamp] = useState("1766304000");
  const [rawBody, setRawBody] = useState(
    '{"id":"evt_01J9","type":"invoice.paid","data":{"amount":4900,"currency":"usd"}}',
  );
  const [computed, setComputed] = useState<{
    secret: string;
    timestamp: string;
    rawBody: string;
    value: string;
  } | null>(null);
  const computedSig =
    computed?.secret === secret &&
    computed.timestamp === timestamp &&
    computed.rawBody === rawBody
      ? computed.value
      : "";
  const [providedSig, setProvidedSig] = useState("");
  const [verification, setVerification] = useState<{
    secret: string;
    timestamp: string;
    rawBody: string;
    signature: string;
    result: string;
  } | null>(null);
  const result =
    verification?.secret === secret &&
    verification.timestamp === timestamp &&
    verification.rawBody === rawBody &&
    verification.signature === providedSig
      ? verification.result
      : "";
  const signatureSyntaxValid = /^v1=[0-9a-f]{64}$/i.test(providedSig);

  async function verifySample() {
    if (!signatureSyntaxValid) return;
    const snapshot = { secret, timestamp, rawBody, signature: providedSig };
    try {
      const encoder = new TextEncoder();
      const key = await crypto.subtle.importKey(
        "raw",
        encoder.encode(secret),
        { name: "HMAC", hash: "SHA-256" },
        false,
        ["verify"],
      );
      const tag = Uint8Array.from(
        providedSig.slice(3).match(/../g) ?? [],
        (octet) => Number.parseInt(octet, 16),
      );
      const matches = await crypto.subtle.verify(
        "HMAC",
        key,
        tag,
        encoder.encode(`${timestamp}.${rawBody}`),
      );
      setVerification({
        ...snapshot,
        result: matches
          ? "Signature matches the sample."
          : "Signature does not match the sample.",
      });
    } catch {
      setVerification({
        ...snapshot,
        result: "Signature verification is unavailable in this browser.",
      });
    }
  }

  // Replay simulator state
  const [simStep, setSimStep] = useState(0);
  const [replayed, setReplayed] = useState(false);

  useEffect(() => {
    let active = true;
    const payload = `${timestamp}.${rawBody}`;
    computeHmacSha256Hex(secret, payload)
      .then((hex) => {
        if (active)
          setComputed({ secret, timestamp, rawBody, value: `v1=${hex}` });
      })
      .catch(() => {
        if (active)
          setComputed({
            secret,
            timestamp,
            rawBody,
            value: "Unavailable in this browser context",
          });
      });
    return () => {
      active = false;
    };
  }, [secret, timestamp, rawBody]);

  const jsonPayload = JSON.stringify(
    {
      endpoint: "DESTINATION_UUID",
      event_type: eventType,
      payload: { invoice_id: "inv_1042", amount_cents: 4900, currency: "USD" },
    },
    null,
    2,
  );

  const snippets: Record<CodeLang, string> = canCopyRequest
    ? {
        curl: `curl -X POST '${targetOrigin ?? "https://api.hookstride.com"}/api/v2/events/' \\
  -H "Authorization: Bearer $HOOKSTRIDE_API_KEY" \\
  -H "Idempotency-Key: ${idempotencyKey}" \\
  -H "Content-Type: application/json" \\
  -d '${JSON.stringify({ endpoint: "DESTINATION_UUID", event_type: eventType, payload: { invoice_id: "inv_1042", amount_cents: 4900, currency: "USD" } })}'`,
        go: `body := []byte(\`${jsonPayload}\`)
req, _ := http.NewRequest("POST", "${targetOrigin ?? "https://api.hookstride.com"}/api/v2/events/", bytes.NewReader(body))
req.Header.Set("Authorization", "Bearer "+os.Getenv("HOOKSTRIDE_API_KEY"))
req.Header.Set("Idempotency-Key", "${idempotencyKey}")
req.Header.Set("Content-Type", "application/json")
resp, err := http.DefaultClient.Do(req)`,
        python: `import os, requests

res = requests.post(
    "${targetOrigin ?? "https://api.hookstride.com"}/api/v2/events/",
    headers={
        "Authorization": f"Bearer {os.environ['HOOKSTRIDE_API_KEY']}",
        "Idempotency-Key": "${idempotencyKey}",
    },
    json={
        "endpoint": "DESTINATION_UUID",
        "event_type": "${eventType}",
        "payload": {"invoice_id": "inv_1042", "amount_cents": 4900, "currency": "USD"},
    },
    timeout=15,
)
res.raise_for_status()`,
        ts: `const res = await fetch("${targetOrigin ?? "https://api.hookstride.com"}/api/v2/events/", {
  method: "POST",
  headers: {
    Authorization: \`Bearer \${process.env.HOOKSTRIDE_API_KEY}\`,
    "Idempotency-Key": "${idempotencyKey}",
    "Content-Type": "application/json",
  },
  body: JSON.stringify({
    endpoint: "DESTINATION_UUID",
    event_type: "${eventType}",
    payload: { invoice_id: "inv_1042", amount_cents: 4900, currency: "USD" },
  }),
});`,
      }
    : {
        curl: "Enter valid example fields and a supported API origin.",
        go: "Enter valid example fields and a supported API origin.",
        python: "Enter valid example fields and a supported API origin.",
        ts: "Enter valid example fields and a supported API origin.",
      };

  async function copySnippet(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  }

  return (
    <section
      id="interactive-workbench"
      className="overflow-hidden rounded-2xl border border-zinc-800 bg-[#0d0d10] shadow-2xl scroll-mt-24"
    >
      {/* Task Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 bg-[#111114] px-4 py-3">
        <div
          className="flex flex-wrap gap-1.5"
          role="group"
          aria-label="Interactive docs workbench"
        >
          {[
            { id: "send", label: "Send Event", icon: Send },
            { id: "verify", label: "HMAC Verifier", icon: ShieldCheck },
            { id: "replay", label: "Retry & DLQ Sim", icon: RotateCcw },
          ].map(({ id, label, icon: Icon }) => {
            const active = tab === id;
            return (
              <button
                key={id}
                type="button"
                aria-pressed={active}
                onClick={() => setTab(id as WorkbenchTab)}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                  active
                    ? "bg-orange-500 text-white"
                    : "border border-zinc-800 bg-[#09090b] text-zinc-400 hover:text-zinc-100"
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {label}
              </button>
            );
          })}
        </div>
        <span className="inline-flex items-center gap-1.5 font-mono text-[10px] text-zinc-500">
          <Terminal className="h-3 w-3 text-emerald-400" />
          Local browser preview • no requests sent
        </span>
      </div>

      {/* Tab 1: Live Request Builder */}
      {tab === "send" && (
        <div className="grid grid-cols-1 gap-6 p-5 lg:grid-cols-12">
          <div className="space-y-4 lg:col-span-5">
            <div>
              <h3 className="text-sm font-semibold text-zinc-100">
                Build an outbound request
              </h3>
              <p className="mt-1 text-xs text-zinc-400">
                Edit the event type and idempotency key to generate a local
                example targeting{" "}
                <code className="font-mono text-orange-300">
                  /api/v2/events/
                </code>
                . Replace DESTINATION_UUID with your project destination ID and
                use your project key from a secret store. Availability depends
                on the environment; verify v2 health before migrating existing
                integrations.
              </p>
            </div>
            <label className="block space-y-1.5">
              <span className="font-mono text-[10px] uppercase text-zinc-500">
                event_type
              </span>
              <input
                value={eventType}
                maxLength={160}
                aria-invalid={!safeEvent}
                onChange={(e) => setEventType(e.target.value)}
                className="w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 font-mono text-xs text-zinc-100 focus:border-orange-500 focus:outline-none"
              />
            </label>
            <label className="block space-y-1.5">
              <span className="font-mono text-[10px] uppercase text-zinc-500">
                Idempotency-Key
              </span>
              <input
                value={idempotencyKey}
                maxLength={128}
                aria-invalid={!safeKey}
                onChange={(e) => setIdempotencyKey(e.target.value)}
                className="w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 font-mono text-xs text-zinc-100 focus:border-orange-500 focus:outline-none"
              />
            </label>
            {!canCopyRequest && (
              <p role="status" className="text-xs text-amber-300">
                Use 1–128 characters for a key and 1–160 for an event type:
                letters, numbers, dot, colon, dash or underscore. Copy is
                available only for a supported Hookstride API origin or
                localhost.
              </p>
            )}
            <div className="flex items-center gap-2 rounded-lg border border-zinc-800/80 bg-[#09090b] px-3 py-2 text-[11px] text-zinc-400">
              <KeyRound className="h-3.5 w-3.5 shrink-0 text-amber-300" />
              <span className="min-w-0 wrap-break-word">
                Requires project key (
                <code className="font-mono text-zinc-200">whrk_...</code>).
                Returns{" "}
                <code className="whitespace-nowrap font-mono text-emerald-400">
                  201
                </code>{" "}
                on accept or{" "}
                <code className="whitespace-nowrap font-mono text-amber-300">
                  409
                </code>{" "}
                on duplicate conflict.
              </span>
            </div>
          </div>

          <div className="overflow-hidden rounded-xl border border-zinc-800 bg-[#09090b] lg:col-span-7">
            <div className="flex items-center justify-between border-b border-zinc-800 bg-[#111114] px-3 py-2">
              <div className="flex gap-1">
                {(["curl", "go", "python", "ts"] as const).map((l) => (
                  <button
                    key={l}
                    type="button"
                    aria-pressed={lang === l}
                    onClick={() => setLang(l)}
                    className={`rounded px-2 py-0.5 font-mono text-[11px] uppercase cursor-pointer ${
                      lang === l
                        ? "border border-orange-500/40 bg-orange-500/15 text-orange-300"
                        : "text-zinc-500 hover:text-zinc-200"
                    }`}
                  >
                    {l === "ts" ? "TypeScript" : l}
                  </button>
                ))}
              </div>
            </div>
            <div className="docs-copy-box docs-copy-box-workbench">
              <pre
                className="overflow-x-auto p-4 font-mono text-xs leading-relaxed text-zinc-300"
                tabIndex={0}
                aria-label="Code example"
              >
                <code>{snippets[lang]}</code>
              </pre>
              <button
                type="button"
                disabled={!canCopyRequest}
                onClick={() => {
                  if (canCopyRequest) void copySnippet(snippets[lang]);
                }}
                aria-label={copied ? "Copied" : "Copy"}
                title={copied ? "Copied" : "Copy code"}
                className="mini-copy docs-copy-icon docs-copy-inside disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {copied ? (
                  <Check
                    className="h-4 w-4 text-emerald-400"
                    aria-hidden="true"
                  />
                ) : (
                  <Copy className="h-4 w-4" aria-hidden="true" />
                )}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Tab 2: Local HMAC-SHA256 Verifier */}
      {tab === "verify" && (
        <div className="grid grid-cols-1 gap-6 p-5 lg:grid-cols-2">
          <div className="space-y-3">
            <div>
              <h3 className="text-sm font-semibold text-zinc-100">
                Verify a sample legacy HMAC-SHA256 signature
              </h3>
              <p className="mt-1 text-xs text-zinc-400">
                This local-only verifier uses sample data. Never paste
                production signing keys or customer payloads. Legacy Hookstride
                HMAC signs{" "}
                <code className="font-mono text-orange-300">{`{timestamp}.{raw_body}`}</code>
                ; this is not the Standard Webhooks signature format. Verify the
                actual raw request bytes and timestamp in your receiver.
              </p>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="block space-y-1">
                <span className="font-mono text-[10px] uppercase text-zinc-500">
                  Signing secret
                </span>
                <input
                  type="password"
                  autoComplete="off"
                  value={secret}
                  onChange={(e) => setSecret(e.target.value)}
                  className="w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-1.5 font-mono text-xs text-zinc-100"
                />
              </label>
              <label className="block space-y-1">
                <span className="font-mono text-[10px] uppercase text-zinc-500">
                  Timestamp header
                </span>
                <input
                  value={timestamp}
                  inputMode="numeric"
                  maxLength={20}
                  onChange={(e) => setTimestamp(e.target.value)}
                  className="w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-1.5 font-mono text-xs text-zinc-100"
                />
              </label>
            </div>
            <label className="block space-y-1">
              <span className="font-mono text-[10px] uppercase text-zinc-500">
                Raw JSON body
              </span>
              <textarea
                rows={4}
                value={rawBody}
                onChange={(e) => setRawBody(e.target.value)}
                className="w-full rounded-lg border border-zinc-800 bg-[#09090b] p-3 font-mono text-xs text-zinc-200"
              />
            </label>
          </div>

          <div className="flex flex-col justify-between space-y-4 rounded-xl border border-zinc-800 bg-[#09090b] p-4">
            <div className="space-y-3">
              <div>
                <div className="mb-1 font-mono text-[10px] uppercase text-zinc-500">
                  Signed string
                </div>
                <pre
                  className="overflow-x-auto rounded-lg border border-zinc-800 bg-[#111114] p-2.5 font-mono text-[11px] text-zinc-300"
                  tabIndex={0}
                  aria-label="Code example"
                >
                  <code>{`${timestamp}.${rawBody}`}</code>
                </pre>
              </div>
              <div>
                <div className="mb-1 font-mono text-[10px] uppercase text-zinc-500">
                  Expected signature header
                </div>
                <div className="docs-copy-box docs-copy-box-signature rounded-lg border border-emerald-500/30 bg-emerald-500/10">
                  <div className="break-all p-3 font-mono text-xs text-emerald-300">
                    {computedSig || "Calculating…"}
                  </div>
                  <button
                    type="button"
                    disabled={!/^v1=[0-9a-f]{64}$/.test(computedSig)}
                    onClick={() => void copySnippet(computedSig)}
                    aria-label={copied ? "Copied signature" : "Copy signature"}
                    title={copied ? "Copied signature" : "Copy signature"}
                    className="mini-copy docs-copy-icon docs-copy-inside disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    {copied ? (
                      <Check className="h-4 w-4" aria-hidden="true" />
                    ) : (
                      <Copy className="h-4 w-4" aria-hidden="true" />
                    )}
                  </button>
                </div>
              </div>
              <label className="block space-y-1">
                <span className="font-mono text-[10px] uppercase text-zinc-500">
                  Sample signature header
                </span>
                <input
                  value={providedSig}
                  maxLength={67}
                  autoComplete="off"
                  placeholder="v1=…"
                  onChange={(event) => setProvidedSig(event.target.value)}
                  className="w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-1.5 font-mono text-xs text-zinc-100"
                />
              </label>
              <button
                type="button"
                disabled={!signatureSyntaxValid}
                onClick={() => void verifySample()}
                className="rounded-lg bg-orange-500 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
              >
                Verify sample signature
              </button>
              <p role="status" className="text-xs text-zinc-300">
                {result}
              </p>
            </div>
          </div>
        </div>
      )}

      {/* Tab 3: Failure, Backoff & DLQ Replay Simulator */}
      {tab === "replay" && (
        <div className="space-y-5 p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-semibold text-zinc-100">
                Simulate delivery backoff &amp; DLQ replay
              </h3>
              <p className="mt-1 text-xs text-zinc-400">
                Step through the default exponential retry schedule (30s → 6h)
                and replay once the destination recovers.
              </p>
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => {
                  if (replayed) {
                    setReplayed(false);
                    setSimStep(0);
                  } else
                    setSimStep((s) => Math.min(s + 1, RETRY_STEPS.length - 1));
                }}
                disabled={simStep === RETRY_STEPS.length - 1 && !replayed}
                className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-100 hover:bg-zinc-800 disabled:opacity-40 cursor-pointer"
              >
                <Play className="h-3.5 w-3.5" />
                {replayed ? "Reset simulation" : "Next attempt"}
              </button>
              <button
                type="button"
                disabled={simStep !== RETRY_STEPS.length - 1 || replayed}
                onClick={() => {
                  if (simStep === RETRY_STEPS.length - 1) setReplayed(true);
                }}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-500 cursor-pointer"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                Replay event
              </button>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
            {RETRY_STEPS.map((item) => {
              const reached = item.step <= simStep;
              const isCurrent = item.step === simStep && !replayed;
              return (
                <div
                  key={item.label}
                  className={`rounded-xl border p-3 transition-colors ${
                    replayed
                      ? "border-zinc-800 bg-[#09090b] opacity-60"
                      : isCurrent
                        ? item.state === "dlq"
                          ? "border-amber-500/50 bg-amber-500/10"
                          : "border-rose-500/50 bg-rose-500/10"
                        : reached
                          ? "border-zinc-700 bg-[#111114]"
                          : "border-zinc-800/60 bg-[#09090b] opacity-40"
                  }`}
                >
                  <div className="font-mono text-[10px] text-zinc-500">
                    {item.label}
                  </div>
                  <div className="mt-1 font-mono text-sm font-semibold text-zinc-100">
                    +{item.delay}
                  </div>
                  <div
                    className={`mt-1 font-mono text-[10px] ${
                      item.state === "dlq" ? "text-amber-300" : "text-rose-400"
                    }`}
                  >
                    {item.status}
                  </div>
                </div>
              );
            })}
          </div>

          {replayed && (
            <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 text-xs text-emerald-300">
              <strong className="font-semibold">
                Simulated receiver response (200 OK):
              </strong>{" "}
              Manual replay creates a new event linked to the original; it is
              not an automatic retry. A real manual replay uses allowance.
            </div>
          )}
        </div>
      )}
    </section>
  );
}
