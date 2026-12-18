"use client";


const STATUS_STYLES: Record<string, string> = {
  Active: "bg-emerald-500/12 text-emerald-300 border-emerald-500/25",
  Delivered: "bg-emerald-500/12 text-emerald-300 border-emerald-500/25",
  Closed: "bg-emerald-500/12 text-emerald-300 border-emerald-500/25",
  Verified: "bg-emerald-500/12 text-emerald-300 border-emerald-500/25",
  "Auto-Replay ON": "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
  "Manual Only": "bg-zinc-800/90 text-zinc-400 border-zinc-700",
  Retrying: "bg-amber-500/12 text-amber-300 border-amber-500/25",
  Degraded: "bg-amber-500/12 text-amber-300 border-amber-500/25",
  "Half-Open": "bg-amber-500/12 text-amber-300 border-amber-500/25",
  "Pending Invite": "bg-amber-500/12 text-amber-300 border-amber-500/25",
  "Pending Verification": "bg-amber-500/12 text-amber-300 border-amber-500/25",
  "Failed / DLQ": "bg-rose-500/12 text-rose-300 border-rose-500/25",
  Open: "bg-rose-500/12 text-rose-300 border-rose-500/25",
  Paused: "bg-zinc-800 text-zinc-400 border-zinc-700",
};

export function StatusPill({ status }: { status: string }) {
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-mono border ${
        STATUS_STYLES[status] || "bg-zinc-800 text-zinc-300 border-zinc-700"
      }`}
    >
      {status}
    </span>
  );
}

export function HighlightText({
  text,
  query,
}: {
  text: unknown;
  query?: string;
}) {
  const str = String(text ?? "");
  if (!query || !query.trim()) return <>{str}</>;
  const escaped = query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const parts = str.split(new RegExp(`(${escaped})`, "gi"));
  return (
    <>
      {parts.map((part, i) =>
        part.toLowerCase() === query.toLowerCase() ? (
          <mark
            key={i}
            className="bg-indigo-500/35 text-indigo-100 rounded px-0.5"
          >
            {part}
          </mark>
        ) : (
          part
        ),
      )}
    </>
  );
}

export interface FeaturePendingNoticeProps {
  title: string;
  endpointContract: string;
  description: string;
  onProbeEndpoint: () => void;
  probing: boolean;
}

export function FeaturePendingNotice({
  title,
  endpointContract,
  description,
  onProbeEndpoint,
  probing,
}: FeaturePendingNoticeProps) {
  return (
    <div className="p-4 rounded-xl bg-[#111113] border border-indigo-500/30 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
      <div className="space-y-1 text-xs">
        <div className="flex items-center gap-2 flex-wrap">
          <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 font-mono text-[10px] uppercase">
            Awaiting Backend Endpoint
          </span>
          <span className="font-semibold text-zinc-100">{title}</span>
        </div>
        <p className="text-zinc-400 leading-relaxed">{description}</p>
        <p className="font-mono text-[11px] text-zinc-500">
          Target Contract: {endpointContract}
        </p>
      </div>
      <button
        type="button"
        onClick={onProbeEndpoint}
        disabled={probing}
        className="shrink-0 px-3 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-xs font-mono text-zinc-200 cursor-pointer"
      >
        {probing ? "Probing..." : "Test API Readiness"}
      </button>
    </div>
  );
}
