"use client";

import { useId, useState, useSyncExternalStore } from "react";

type ContractMode = "envelope" | "passthrough";

const subscribe = () => () => {};
const mounted = () => true;
const notMounted = () => false;

const exampleInput = JSON.stringify({
  event: "invoice.paid",
  data: { customer: "cus_example", amount_paid: 12500, currency: "usd" },
}, null, 2);

function objectValue(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown> : null;
}

/** Preview a draft only; this does not implement or persist a Live delivery contract. */
function transformPreview(source: string, mode: ContractMode, topic: string) {
  let parsed: unknown;
  try {
    parsed = JSON.parse(source);
  } catch {
    return { result: "", error: "Invalid JSON. Fix the input to preview your transformation." };
  }
  if (mode === "passthrough") return { result: JSON.stringify(parsed, null, 2), error: "" };
  const payload = objectValue(parsed);
  if (!payload) return { result: "", error: "The envelope preview needs a JSON object." };
  const data = objectValue(payload.data);
  return {
    result: JSON.stringify({
      hookstride_schema: "2026-12",
      topic: topic.trim() || (typeof payload.event === "string" && payload.event) || "custom.event",
      account_ref: typeof data?.customer === "string" ? data.customer : "cus_unknown",
      settled_minor_units: typeof data?.amount_paid === "number" && Number.isFinite(data.amount_paid) ? data.amount_paid : 0,
      currency: typeof data?.currency === "string" && data.currency ? data.currency.toUpperCase() : "USD",
    }, null, 2),
    error: "",
  };
}

type PreviewProps = {
  input: string;
  mode: ContractMode;
  topic: string;
  onInput: (next: string) => void;
  onMode: (next: ContractMode) => void;
  onTopic: (next: string) => void;
};

export function DashboardRoutingPreview({ input, mode, topic, onInput, onMode, onTopic }: PreviewProps) {
  const titleId = useId();
  const isHydrated = useSyncExternalStore(subscribe, mounted, notMounted);
  const { result, error } = transformPreview(input, mode, topic);
  const fieldClass = "min-w-0 rounded-lg border border-[var(--console-border)] bg-[var(--console-canvas)] px-2.5 py-1.5 text-[var(--console-text)]";
  return (
    <section className="hs-reference-settings-card space-y-4" aria-labelledby={titleId}>
      <div>
        <h2 id={titleId}>Payload transform preview</h2>
        <p>Preview a draft locally. It does not save a rule, send data, or check a backend API.</p>
      </div>
      <div className="flex flex-wrap items-start gap-3 text-xs">
        <label className="grid gap-1">
          Contract mode
          <select disabled={!isHydrated} className={fieldClass} value={mode} onChange={event => onMode(event.target.value as ContractMode)}>
            <option value="envelope">Normalized Envelope Mapping</option>
            <option value="passthrough">Raw Payload Passthrough</option>
          </select>
        </label>
        {mode === "envelope" && <label className="grid gap-1">
          Mapped topic
          <input disabled={!isHydrated} className={fieldClass} type="text" value={topic} onChange={event => onTopic(event.target.value)} />
        </label>}
      </div>
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <label className="grid min-w-0 gap-2 text-xs">
          Raw input JSON
          <textarea disabled={!isHydrated} className={`${fieldClass} w-full font-mono`} rows={10} value={input}
            onChange={event => onInput(event.target.value)} spellCheck={false} />
        </label>
        <div className="min-w-0 space-y-2 text-xs">
          <h3 className="text-xs font-semibold">Transformed output preview</h3>
          {error
            ? <p role="status">{error}</p>
            : <pre className={`${fieldClass} overflow-x-auto whitespace-pre-wrap break-words font-mono`}>{result}</pre>}
        </div>
      </div>
    </section>
  );
}

export function LiveRoutingPreview() {
  const [input, setInput] = useState(exampleInput);
  const [mode, setMode] = useState<ContractMode>("envelope");
  const [topic, setTopic] = useState("billing.invoice.settled");
  return <DashboardRoutingPreview input={input} mode={mode} topic={topic}
    onInput={setInput} onMode={setMode} onTopic={setTopic} />;
}
