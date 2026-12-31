"use client";

import { useEffect, useMemo, useState } from "react";

type PacketOutcome = "ok" | "retry_503" | "backoff_429" | "dlq_replay";

type PacketSpec = {
  id: string;
  source: "backend" | "stripe" | "shopify" | "github";
  sourceLabel: string;
  label: string;
  receiver: "billing" | "slack" | "discord";
  receiverLabel: string;
  outcome: PacketOutcome;
};

const PACKETS: PacketSpec[] = [
  {
    id: "evt_101",
    source: "backend",
    sourceLabel: "Your backend",
    label: "task.updated",
    receiver: "slack",
    receiverLabel: "Slack notifier",
    outcome: "ok",
  },
  {
    id: "evt_102",
    source: "stripe",
    sourceLabel: "Stripe",
    label: "invoice.paid",
    receiver: "billing",
    receiverLabel: "Billing service",
    outcome: "retry_503",
  },
  {
    id: "evt_103",
    source: "shopify",
    sourceLabel: "Shopify",
    label: "orders/paid",
    receiver: "discord",
    receiverLabel: "Discord ops",
    outcome: "backoff_429",
  },
  {
    id: "evt_104",
    source: "github",
    sourceLabel: "GitHub",
    label: "push",
    receiver: "billing",
    receiverLabel: "Deploy worker",
    outcome: "dlq_replay",
  },
];

const RECEIVERS = [
  { id: "slack", title: "Slack notifier", sub: "Team channel" },
  { id: "billing", title: "Billing & deploy", sub: "Retries & replay" },
  { id: "discord", title: "Discord ops", sub: "Commerce alerts" },
] as const;

const STAGE_LABELS = [
  "01 · Intake & HMAC sign",
  "02 · Queue & fan-out",
  "03 · Endpoint response",
  "04 · Retry / backoff / DLQ",
  "05 · Replay & 200 OK",
] as const;

function receiverBadge(
  receiver: "slack" | "billing" | "discord",
  activePacket: PacketSpec,
  stageIndex: number,
): { label: string; className: string } {
  const isTarget = activePacket.receiver === receiver;

  if (isTarget && (stageIndex === 2 || stageIndex === 3)) {
    if (
      activePacket.outcome === "retry_503" ||
      activePacket.outcome === "dlq_replay"
    ) {
      return {
        label: "503",
        className: "bg-amber-500/15 text-amber-300",
      };
    }
    if (activePacket.outcome === "backoff_429") {
      return {
        label: "429",
        className: "bg-orange-500/15 text-orange-300",
      };
    }
  }

  if (isTarget && stageIndex === 4 && activePacket.outcome !== "ok") {
    return {
      label: "200 · retried",
      className: "bg-emerald-500/15 text-emerald-300",
    };
  }

  return {
    label: "200 OK",
    className: "bg-emerald-500/15 text-emerald-300",
  };
}

function StreamDots({
  active,
  tone = "orange",
  step,
  reverse = false,
}: {
  active: boolean;
  tone?: "orange" | "emerald" | "amber";
  step: number;
  reverse?: boolean;
}) {
  const count = 6;
  const head = reverse ? count - 1 - (step % count) : step % count;

  const toneClass =
    tone === "emerald"
      ? "text-emerald-400"
      : tone === "amber"
        ? "text-amber-400"
        : "text-orange-400";

  return (
    <span
      aria-hidden="true"
      className="inline-flex items-center font-mono text-xs tracking-[0.22em] select-none"
    >
      {Array.from({ length: count }, (_, i) => {
        const dist = Math.abs(i - head);
        const opacityClass = !active
          ? "text-zinc-700"
          : dist === 0
            ? `${toneClass} font-bold`
            : dist === 1
              ? `${toneClass} opacity-75`
              : "text-zinc-600";

        return (
          <span
            key={i}
            className={`transition-colors duration-300 ${opacityClass}`}
          >
            .
          </span>
        );
      })}
    </span>
  );
}

export function DeliveryFlowDiagram() {
  const [tick, setTick] = useState(0);
  const [playing, setPlaying] = useState(true);

  useEffect(() => {
    const prefersReduced =
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (prefersReduced || !playing) return;

    const id = window.setInterval(() => {
      setTick((t) => t + 1);
    }, 650);
    return () => window.clearInterval(id);
  }, [playing]);

  const activePacket = PACKETS[Math.floor(tick / 5) % PACKETS.length];
  const stageIndex = tick % STAGE_LABELS.length;

  const statusLine = useMemo(() => {
    const code =
      stageIndex === 2 || stageIndex === 3
        ? activePacket.outcome === "backoff_429"
          ? "429"
          : activePacket.outcome === "ok"
            ? "200 OK"
            : "503"
        : stageIndex === 4 && activePacket.outcome !== "ok"
          ? "200 · retried"
          : "200 OK";

    return `${activePacket.id} (${activePacket.label}) · ${activePacket.sourceLabel} → Hookstride → ${activePacket.receiverLabel} · ${code}`;
  }, [activePacket, stageIndex]);

  const isInbound = activePacket.source !== "backend";

  return (
    <section
      aria-label="Animated Hookstride webhook delivery, failure, retry, and replay flow"
      className="rounded-2xl border border-zinc-800 bg-[#111114] p-5 sm:p-6"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-800/80 pb-3.5">
        <div>
          <div className="font-mono text-[10px] uppercase tracking-wider text-orange-400">
            Illustrative delivery pipeline
          </div>
          <h3 className="mt-0.5 text-base font-semibold text-zinc-100">
            Outbound backends &amp; external sources through Hookstride
          </h3>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" onClick={() => setTick(t => t + 1)} className="rounded-md border border-zinc-800 px-2 py-1 text-xs text-zinc-300">Next stage</button>
          <button type="button" onClick={() => setPlaying(p => !p)} className="rounded-md border border-zinc-800 px-2 py-1 text-xs text-zinc-300">{playing ? "Pause demo" : "Play demo"}</button>
          <span className="rounded-md border border-zinc-800 bg-[#09090b] px-2.5 py-1 font-mono text-[10px] text-zinc-400">{STAGE_LABELS[stageIndex]}</span>
        </div>
      </div>

      {/* 5-column flow: Sources -> dots -> Hookstride -> dots -> Receivers */}
      <div className="mt-5 grid grid-cols-1 gap-3 lg:grid-cols-[minmax(0,1fr)_auto_minmax(0,1.25fr)_auto_minmax(0,1fr)] lg:items-center">
        {/* Sources */}
        <div className="space-y-2.5">
          <div className="font-mono text-[10px] uppercase tracking-wider text-zinc-500">
            Sources
          </div>
          <div
            className={`rounded-xl border p-3.5 transition-colors ${
              activePacket.source === "backend"
                ? "border-orange-500/60 bg-orange-500/10"
                : "border-zinc-800 bg-[#09090b]"
            }`}
          >
            <div className="font-mono text-[10px] text-orange-300">
              POST /api/v1/events/
            </div>
            <div className="mt-1 text-sm font-semibold text-zinc-100">
              Your backend
            </div>
            <div className="mt-0.5 text-xs text-zinc-400">
              task.updated · order.paid
            </div>
          </div>
          <div
            className={`rounded-xl border p-3.5 transition-colors ${
              isInbound
                ? "border-orange-500/60 bg-orange-500/10"
                : "border-zinc-800 bg-[#09090b]"
            }`}
          >
            <div className="font-mono text-[10px] text-zinc-400">
              INBOUND GATEWAY
            </div>
            <div className="mt-1 text-sm font-semibold text-zinc-100">
              External sources
            </div>
            <div className="mt-0.5 text-xs text-zinc-400">
              Catalog sources, including Standard Webhooks and custom HMAC
            </div>
          </div>
        </div>

        {/* Left stream */}
        <div className="flex flex-col items-center justify-center gap-1 py-1 lg:px-1">
          <StreamDots active={stageIndex <= 1} step={tick} />
          <span className="font-mono text-[9px] uppercase text-zinc-500">
            {isInbound ? "verify" : "ingest"}
          </span>
        </div>

        {/* Hookstride Core */}
        <div className="flex flex-col justify-between rounded-xl border border-orange-500/35 bg-[#09090b] p-4">
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono text-[10px] uppercase tracking-wider text-orange-400">
              Hookstride core
            </span>
            <span className="font-mono text-[10px] text-zinc-500">
              {activePacket.id}
            </span>
          </div>

          <div className="my-3.5 grid grid-cols-3 gap-2 text-center font-mono text-[11px]">
            <div
              className={`rounded-lg border px-2 py-2.5 transition-colors ${
                stageIndex === 0
                  ? "border-orange-500 bg-orange-500/15 text-orange-200"
                  : "border-zinc-800 bg-[#111114] text-zinc-400"
              }`}
            >
              HMAC sign
            </div>
            <div
              className={`rounded-lg border px-2 py-2.5 transition-colors ${
                stageIndex === 1 || stageIndex === 2
                  ? "border-orange-500 bg-orange-500/15 text-orange-200"
                  : "border-zinc-800 bg-[#111114] text-zinc-400"
              }`}
            >
              Retry queue
            </div>
            <div
              className={`rounded-lg border px-2 py-2.5 transition-colors ${
                stageIndex === 3 || stageIndex === 4
                  ? "border-orange-500 bg-orange-500/15 text-orange-200"
                  : "border-zinc-800 bg-[#111114] text-zinc-400"
              }`}
            >
              DLQ &amp; replay
            </div>
          </div>

          <div className="flex items-center justify-between rounded-lg border border-zinc-800 bg-[#111114] px-3 py-2 font-mono text-[11px] text-zinc-300">
            <span>
              <span className="text-orange-400">event:</span> {activePacket.label}
            </span>
            <span className="text-zinc-500">{activePacket.sourceLabel}</span>
          </div>
        </div>

        {/* Right stream */}
        <div className="flex flex-col items-center justify-center gap-1 py-1 lg:px-1">
          <StreamDots
            active={stageIndex >= 1}
            step={tick}
            reverse={stageIndex === 3}
            tone={
              activePacket.outcome === "ok" || stageIndex === 4
                ? "emerald"
                : activePacket.outcome === "retry_503" && stageIndex === 2
                  ? "amber"
                  : "orange"
            }
          />
          <span className="font-mono text-[9px] uppercase text-zinc-500">
            {stageIndex === 3
              ? "retry/DLQ"
              : stageIndex === 4
                ? "replay"
                : "deliver"}
          </span>
        </div>

        {/* Receivers */}
        <div className="space-y-2">
          <div className="font-mono text-[10px] uppercase tracking-wider text-zinc-500">
            Receivers
          </div>

          {RECEIVERS.map((r) => {
            const isTarget = activePacket.receiver === r.id;
            const badge = receiverBadge(r.id, activePacket, stageIndex);
            const subtext =
              isTarget && activePacket.outcome === "dlq_replay"
                ? "DLQ → replayed"
                : isTarget && activePacket.outcome === "backoff_429"
                  ? "Rate-limit backoff"
                  : r.sub;

            return (
              <div
                key={r.id}
                className={`flex items-center justify-between rounded-xl border px-3.5 py-2.5 transition-colors ${
                  isTarget
                    ? stageIndex === 2 || stageIndex === 3
                      ? activePacket.outcome === "ok"
                        ? "border-emerald-500/50 bg-emerald-500/10"
                        : activePacket.outcome === "backoff_429"
                          ? "border-orange-500/60 bg-orange-500/10"
                          : "border-amber-500/50 bg-amber-500/10"
                      : "border-emerald-500/40 bg-emerald-500/5"
                    : "border-zinc-800 bg-[#09090b]"
                }`}
              >
                <div>
                  <div className="text-xs font-semibold text-zinc-100">
                    {r.title}
                  </div>
                  <div className="font-mono text-[10px] text-zinc-400">
                    {subtext}
                  </div>
                </div>
                <span
                  className={`rounded px-2 py-0.5 font-mono text-[10px] transition-colors ${badge.className}`}
                >
                  {badge.label}
                </span>
              </div>
            );
          })}
        </div>
      </div>

      <div
        role="status"
        aria-live={playing ? "off" : "polite"}
        className="mt-4 rounded-xl border border-zinc-800 bg-[#09090b] px-4 py-2.5 font-mono text-xs text-zinc-300"
      >
        {statusLine}
      </div>
    </section>
  );
}