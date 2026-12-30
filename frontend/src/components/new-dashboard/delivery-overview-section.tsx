"use client";

import { deliveryStreamLabel, type DeliveryStreamStatus } from "./use-delivery-stream";

import React from "react";
import { ArrowDownRight, ArrowUpRight, Check, Copy, Plus, RefreshCw } from "lucide-react";
import { summarizeDeliveries } from "./delivery-telemetry";
import { StatusPill } from "./ui-primitives";
import { useCurrentTime } from "./use-current-time";
import { formatSuccessLatency } from "@/lib/destination-observability";

export interface TrafficPoint {
  label: string;
  delivered: number;
  retried: number;
  failed: number;
}

export interface OverviewEndpoint {
  id: string;
  name: string;
  url: string;
  status: string;
  successRate: number | string;
  avgLatency: number | string;
  secret: string;
  transport?: "http" | "polling" | null;
  autoReplay?: { enabled?: boolean; status?: string };
}

export interface OverviewEvent {
  id: string;
  timestamp: string;
  status: string;
  eventType: string;
  relativeTime: string;
  destinationName: string;
  httpCode: number;
  latencyMs: number | string;
}

export interface LiveMetrics {
  events?: {
    total?: number;
    terminal_success_rate?: number;
    end_to_end_p95_ms?: number | null;
  };
  queue?: {retrying?:number;failed?:number};
}

export interface DeliveryOverviewSectionProps {
  dlqEvents: OverviewEvent[];
  ranges: string[];
  timeWindow: string;
  setTimeWindow: (win: string) => void;
  trafficSeries: TrafficPoint[];
  trafficStatus?: string;
  maxTrafficVal: number;
  endpoints: OverviewEndpoint[];
  events: OverviewEvent[];
  destinationPhase?: "ready" | "loading" | "unavailable";
  historyPhase?: "ready" | "loading" | "unavailable";
  liveStreamActive: boolean;
  deliveryStreamStatus?: DeliveryStreamStatus;
  setLiveStreamActive: React.Dispatch<React.SetStateAction<boolean>>;
  copiedId: string | null;
  onCopySecret: (text: string, id: string) => void;
  live?: boolean;
  canCopyLiveSecret?: boolean;
  onCopyLiveSecret?: (id: string, trigger: HTMLButtonElement) => void;
  secretAction?: {id:string;action:string} | null;
  onToggleEndpoint: (id: string) => void;
  onOpenAddDestModal: () => void;
  onSelectEvent: (id: string) => void;
  onNavigate: (nav: string) => void;
  isSandboxEnv: boolean;
  metricsLoading?: boolean;
  liveMetrics?: LiveMetrics | null;
  actionableQueueCount?: number | null;
  canCreateDestination?: boolean;
  canEditDestination?: boolean;
}

export function DeliveryOverviewSection({
  dlqEvents,
  ranges,
  timeWindow,
  setTimeWindow,
  trafficSeries,
  trafficStatus,
  maxTrafficVal,
  endpoints,
  events,
  destinationPhase = "ready",
  historyPhase = "ready",
  liveStreamActive,
  deliveryStreamStatus,
  setLiveStreamActive,
  copiedId,
  onCopySecret, live = false, canCopyLiveSecret = false, onCopyLiveSecret, secretAction,
  onToggleEndpoint,
  onOpenAddDestModal,
  onSelectEvent,
  onNavigate,
  isSandboxEnv,
  metricsLoading, liveMetrics, actionableQueueCount,
  canCreateDestination = true,
  canEditDestination = true,
}: DeliveryOverviewSectionProps) {
  const now = useCurrentTime();
  const summary = summarizeDeliveries(
    events.map((event) => ({
      timestamp: event.timestamp,
      status: event.status,
      httpCode: event.httpCode,
      latencyMs:
        typeof event.latencyMs === "number"
          ? event.latencyMs
          : Number(event.latencyMs),
    })),
    now,
    "24h",
  );
  const totalAccepted = summary.accepted.toLocaleString();
  const successRateDisplay = summary.accepted
    ? `${summary.successRate.toFixed(2)}%`
    : "—";
  const p95Display = summary.p95 === null ? "—" : `${summary.p95}ms`;

  const kpis = [
    {
      label: "Total Accepted (24h)",
      value: totalAccepted,
      delta: summary.accepted ? "Recorded" : "No traffic",
      positive: isSandboxEnv || events.length > 0,
      sub: "Transactional durable intake",
    },
    {
      label: "Delivery Success Rate",
      value: successRateDisplay,
      delta: summary.accepted ? "Recorded" : "Idle",
      positive: true,
      sub: "Delivered events in the last 24h",
    },
    {
      label: "End-to-End Latency (p95)",
      value: p95Display,
      delta: summary.accepted ? "Measured" : "Idle",
      positive: true,
      sub: "Recorded delivery latency (24h)",
    },
    {
      label: "Retrying / DLQ Queue",
      value: `${dlqEvents.length}`,
      delta: dlqEvents.length > 0 ? "Attention" : "Clear",
      positive: dlqEvents.length === 0,
      sub: "Auto-replay or manual recovery",
    },
  ];

  if (liveMetrics !== undefined) {
    const actual = liveMetrics?.events;
    const display = (v?: number) =>
      typeof v === "number" ? v.toLocaleString() : "—";
    kpis[0] = {
      ...kpis[0],
      value: display(actual?.total),
      delta: "",
      positive: false,
    };
    kpis[1] = {
      ...kpis[1],
      value:
        typeof actual?.terminal_success_rate === "number"
          ? `${actual.terminal_success_rate.toFixed(2)}%`
          : "—",
      delta: "",
      positive: false,
    };
    const p95 = actual?.end_to_end_p95_ms;
    const retrying = liveMetrics?.queue?.retrying;
    // The retained history failure count is a cohort, not the actionable DLQ.
    // A dedicated marker-bearing queue receipt is the only count authority.
    const failed = actionableQueueCount;
    kpis[2] = { ...kpis[2], value: typeof p95==="number" ? `${p95.toFixed(2)}ms` : "—", delta: "", positive: false };
    kpis[3] = { ...kpis[3], value: `${display(retrying)} / ${display(failed ?? undefined)}`, delta: "", positive: false };
  }


  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        {kpis.map((kpi) => (
          <div
            key={kpi.label}
            className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-2"
          >
            <div className="flex items-center justify-between text-xs text-zinc-400">
              <span>{kpi.label}</span>
              <span
                className={`inline-flex items-center gap-0.5 font-mono text-[11px] ${
                  kpi.positive ? "text-emerald-400" : "text-amber-300"
                }`}
              >
                {!kpi.delta ? null : kpi.positive ? (
                  <ArrowUpRight className="w-3 h-3" />
                ) : (
                  <ArrowDownRight className="w-3 h-3" />
                )}
                {kpi.delta}
              </span>
            </div>
            <div className="text-2xl font-bold font-mono tracking-tight text-zinc-100">
              {metricsLoading ? <span className="block h-8 w-24 rounded bg-zinc-800 motion-safe:animate-pulse" /> : kpi.value}
            </div>
            <p className="text-[11px] text-zinc-500">{kpi.sub}</p>
          </div>
        ))}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div className="lg:col-span-2 p-5 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-col justify-between space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-sm font-semibold text-zinc-100">
                Delivery Throughput & Retry Outcomes
              </h2>
              <p className="text-xs text-zinc-400 mt-0.5">
                Stacked delivery status across active destinations{liveMetrics !== undefined ? " · Retained history" : ""}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-1 bg-[#09090b] p-1 rounded-lg border border-zinc-800">
              {ranges.map((win) => (
                <button
                  key={win}
                  type="button"
                  aria-pressed={timeWindow === win}
                  onClick={() => setTimeWindow(win)}
                  className={`px-2.5 py-1 rounded text-xs font-mono cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed ${
                    timeWindow === win
                      ? "bg-indigo-600 text-white"
                      : "text-zinc-400 hover:text-zinc-200"
                  }`}
                >
                  {win}
                </button>
              ))}
            </div>
          </div>

          <div className="h-48 flex items-end gap-3 pt-4 px-2">
            {trafficStatus === "Loading delivery throughput…" ? (
              <div aria-label="Loading throughput" role="status" className="h-full w-full rounded-lg bg-zinc-800/40 motion-safe:animate-pulse" />
            ) : trafficStatus ? (
              <p role="status" className="m-auto text-xs text-zinc-400">{trafficStatus}</p>
            ) : trafficSeries.map((pt) => {
              const totalPt = pt.delivered + pt.retried + pt.failed;
              const delH =
                totalPt === 0
                  ? 3
                  : pt.delivered === 0
                    ? 0
                    : Math.max(
                        2,
                        Math.round((pt.delivered / maxTrafficVal) * 150),
                      );
              const retH =
                pt.retried === 0
                  ? 0
                  : Math.max(2, Math.round((pt.retried / maxTrafficVal) * 150));
              const failH =
                pt.failed === 0
                  ? 0
                  : Math.max(1, Math.round((pt.failed / maxTrafficVal) * 150));
              return (
                <div
                  key={pt.label}
                  className="flex-1 flex flex-col items-center gap-2"
                >
                  <div className="w-full max-w-11 flex flex-col-reverse rounded-t overflow-hidden">
                    <div
                      style={{ height: `${delH}px` }}
                      className={
                        totalPt === 0
                          ? "bg-zinc-800/80"
                          : "bg-emerald-500/80 hover:bg-emerald-400 transition-all"
                      }
                      title={`Delivered: ${pt.delivered.toLocaleString()}`}
                    />
                    {retH > 0 && (
                      <div
                        style={{ height: `${retH}px` }}
                        className="bg-amber-400/85"
                        title={`Retried: ${pt.retried.toLocaleString()}`}
                      />
                    )}
                    {failH > 0 && (
                      <div
                        style={{ height: `${failH}px` }}
                        className="bg-rose-500/90"
                        title={`Failed: ${pt.failed.toLocaleString()}`}
                      />
                    )}
                  </div>
                  <span className="text-[11px] font-mono text-zinc-500">
                    {pt.label}
                  </span>
                </div>
              );
            })}
          </div>

          <div className="flex items-center justify-between pt-2 border-t border-zinc-800/80 text-[11px] text-zinc-400">
            <div className="flex items-center gap-4">
              <span className="flex items-center gap-1.5">
                <span className="w-2.5 h-2.5 rounded-xs bg-emerald-500" />{" "}
                Delivered
              </span>
              <span className="flex items-center gap-1.5">
                <span className="w-2.5 h-2.5 rounded-xs bg-amber-400" /> Retried
              </span>
              <span className="flex items-center gap-1.5">
                <span className="w-2.5 h-2.5 rounded-xs bg-rose-500" /> Failed /
                DLQ
              </span>
            </div>
            <button
              type="button"
              onClick={() => onNavigate("logs")}
              className="text-indigo-400 hover:text-indigo-300 font-mono cursor-pointer"
            >
              Open Delivery Inspector →
            </button>
          </div>
        </div>

        <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-col justify-between space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <span
                className={`w-2 h-2 rounded-full ${
                  (deliveryStreamStatus ? deliveryStreamStatus === "live" : liveStreamActive)
                    ? "bg-emerald-400 animate-ping"
                    : "bg-zinc-600"
                }`}
              />
              <h2 className="text-sm font-semibold text-zinc-100">
                Live Event Stream
              </h2>
            </div>
            <button
              type="button"
              aria-pressed={liveStreamActive}
              onClick={() => setLiveStreamActive((v) => !v)}
              className="px-2.5 py-1 rounded bg-zinc-900 hover:bg-zinc-800 border border-zinc-800 text-[11px] font-mono text-zinc-300 cursor-pointer"
            >
              {liveStreamActive ? "Pause" : "Resume"}
            </button>
          </div>

          {deliveryStreamStatus && <p role="status" className="text-[11px] text-zinc-400">{deliveryStreamLabel(deliveryStreamStatus)}</p>}
          <div className="space-y-2 max-h-56 overflow-y-auto pr-1">
            {events.slice(0, 6).map((ev) => (
              <button
                key={ev.id}
                type="button"
                onClick={() => onSelectEvent(ev.id)}
                className="w-full text-left p-2.5 rounded-lg bg-[#09090b] hover:bg-zinc-900/90 border border-zinc-800/90 transition-colors cursor-pointer"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-[11px] text-indigo-300 truncate">
                    {ev.eventType}
                  </span>
                  <span className="font-mono text-[10px] text-zinc-500 shrink-0">
                    {ev.relativeTime}
                  </span>
                </div>
                <div className="flex items-center justify-between mt-1 text-[11px]">
                  <span className="text-zinc-400 truncate">
                    {ev.destinationName}
                  </span>
                  <span
                    className={`font-mono ${
                      ev.httpCode < 300 ? "text-emerald-400" : "text-amber-300"
                    }`}
                  >
                    {ev.httpCode} • {typeof ev.latencyMs==="number" ? `${ev.latencyMs}ms` : "—"}
                  </span>
                </div>
              </button>
            ))}
            {events.length === 0 && (
              <div className="py-10 px-4 text-center rounded-lg bg-[#09090b] border border-dashed border-zinc-800 space-y-1.5">
                <p className="text-xs font-medium text-zinc-300">
                  {historyPhase === "loading" ? <span role="status" aria-label="Loading recent deliveries" className="block h-4 rounded bg-zinc-800 motion-safe:animate-pulse" /> :
                    historyPhase === "unavailable" ? "Recent deliveries are unavailable." :
                    "No production events received yet"}
                </p>
                {historyPhase === "ready" && <p className="text-[11px] text-zinc-500">
                  Ingest a live webhook or switch to Testing mode to inspect
                  simulated traffic.
                </p>}
              </div>
            )}
          </div>

          <button
            type="button"
            onClick={() => onNavigate("test-studio")}
            className={isSandboxEnv
              ? "w-full py-2 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-800 text-xs text-zinc-300 cursor-pointer"
              : "w-full py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"}
          >
            {isSandboxEnv ? "Dispatch Synthetic Event" : "Send Test Event"}
          </button>
        </div>
      </div>

      <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
        <div className="p-4 border-b border-zinc-800/90 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-zinc-100">
              Configured Destination Endpoints
            </h2>
            <p className="text-xs text-zinc-400 mt-0.5">
              Real-time delivery health, auto-replay mode, and webhook signing
              credentials
            </p>
          </div>
          <button
            type="button"
            disabled={!canCreateDestination}
            onClick={onOpenAddDestModal}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5" />
            Add Destination
          </button>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500 bg-[#0c0c0e]">
                <th className="py-2.5 px-4">Endpoint</th>
                <th className="py-2.5 px-4">Status & Recovery</th>
                <th className="py-2.5 px-4">Success / Latency</th>
                <th className="py-2.5 px-4">Signing Secret</th>
                <th className="py-2.5 px-4 text-right">Controls</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/70 text-xs">
              {endpoints.map((ep) => (
                <tr key={ep.id} className="hover:bg-zinc-900/50">
                  <td className="py-3 px-4">
                    <div className="font-medium text-zinc-100">{ep.name}</div>
                    <div className="font-mono text-[11px] text-zinc-500 truncate max-w-xs">
                      {ep.url}
                    </div>
                  </td>
                  <td className="py-3 px-4">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <StatusPill status={ep.status} />
                      <StatusPill
                        status={
                          liveMetrics !== undefined
                            ? ep.autoReplay?.status ?? "Auto-Replay Unavailable"
                            : ep.autoReplay?.enabled ? "Auto-Replay ON" : "Manual Only"
                        }
                      />
                    </div>
                  </td>
                  <td className="py-3 px-4 font-mono text-zinc-300">
                    {formatSuccessLatency(ep.successRate, ep.avgLatency)}
                  </td>
                  <td className="py-3 px-4 font-mono text-[11px] text-zinc-400">
                    <div className="flex items-center gap-2" aria-busy={live && secretAction?.id===ep.id}>
                      <span>{live ? ep.transport==="http" ? "••••••••••••" : "—" : ep.secret.slice(0,12)+"..."}</span>
                      {(!live || ep.transport==="http") && <button
                        type="button"
                        disabled={live ? !canCopyLiveSecret || !onCopyLiveSecret : !ep.secret}
                        onClick={event => live ? onCopyLiveSecret?.(ep.id,event.currentTarget) : onCopySecret(ep.secret,ep.id)}
                        className="inline-flex min-h-7 min-w-7 items-center justify-center rounded text-zinc-400 hover:text-zinc-200 disabled:opacity-40 disabled:cursor-not-allowed"
                        title={(live ? canCopyLiveSecret : !!ep.secret) ? "Copy Signing Secret" : "Signing secret unavailable to copy"}
                        aria-label="Copy Signing Secret"
                      >
                        {live && secretAction?.id===ep.id && secretAction.action==="copy" ?
                          <RefreshCw className="w-3.5 h-3.5 animate-spin" aria-hidden="true"/> :
                          copiedId === (live ? "destination-secret:"+ep.id : ep.id) ?
                          <Check className="w-3.5 h-3.5 text-emerald-400" aria-hidden="true"/> :
                          <Copy className="w-3.5 h-3.5" aria-hidden="true"/>}
                      </button>}
                      {live && secretAction?.id===ep.id && secretAction.action==="copy" &&
                        <span role="status" className="sr-only">Retrieving signing secret</span>}
                    </div>
                  </td>
                  <td className="py-3 px-4 text-right">
                    <button
                      type="button"
                      disabled={!canEditDestination}
                      onClick={() => onToggleEndpoint(ep.id)}
                      className="px-2.5 py-1 rounded bg-zinc-900 hover:bg-zinc-800 border border-zinc-800 text-[11px] text-zinc-200 cursor-pointer"
                    >
                      {ep.status === "Paused" ? "Resume" : "Pause"}
                    </button>
                  </td>
                </tr>
              ))}
              {endpoints.length === 0 && (
                <tr>
                  <td colSpan={5} className="py-10 text-center text-zinc-500">
                    {destinationPhase === "loading" ? <span role="status" aria-label="Loading destinations" className="block h-4 rounded bg-zinc-800 motion-safe:animate-pulse" /> :
                      destinationPhase === "unavailable" ? "Destination inventory is unavailable." :
                      "No destination endpoints registered in this environment yet."}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
