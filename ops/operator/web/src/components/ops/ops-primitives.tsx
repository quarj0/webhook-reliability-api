"use client";

import React from "react";
import type { OpsView, TicketStatus } from "./ops-types";

export type Tone = "default" | "indigo" | "emerald" | "amber" | "rose";

export const TONE_CLASSES: Record<Tone, string> = {
  default: "border-zinc-700/80 bg-zinc-800/80 text-zinc-200",
  indigo: "border-indigo-500/35 bg-indigo-500/15 text-orange-200",
  emerald: "border-emerald-500/30 bg-emerald-500/12 text-emerald-300",
  amber: "border-amber-500/30 bg-amber-500/12 text-amber-300",
  rose: "border-rose-500/35 bg-rose-500/12 text-rose-300",
};

export function StatusPill({
  children,
  tone = "default",
}: {
  children: React.ReactNode;
  tone?: Tone;
}) {
  return (
    <span
      className={`inline-flex items-center whitespace-nowrap rounded-full border px-2 py-0.5 font-mono text-[11px] ${TONE_CLASSES[tone]}`}
    >
      {children}
    </span>
  );
}

export function KpiCard({
  label,
  value,
  meta,
}: {
  label: string;
  value: string;
  meta: string;
}) {
  return (
    <div className="grid gap-1.5 rounded-xl border border-zinc-800 bg-[#111113] p-4">
      <span className="font-mono text-[10px] uppercase tracking-wider text-zinc-500">
        {label}
      </span>
      <span className="font-mono text-2xl font-bold tracking-tight tabular-nums text-zinc-100">
        {value}
      </span>
      <span className="text-xs text-zinc-400">{meta}</span>
    </div>
  );
}

export function Panel({
  children,
  className = "",
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div
      className={`overflow-hidden rounded-xl border border-zinc-800 bg-[#111113] ${className}`}
    >
      {children}
    </div>
  );
}

export const TICKET_STATUS_META: Record<
  TicketStatus,
  { label: string; tone: Tone }
> = {
  awaiting_human: { label: "Handoff", tone: "amber" },
  open: { label: "Open", tone: "indigo" },
  waiting_on_user: { label: "Waiting", tone: "default" },
  resolved: { label: "Resolved", tone: "emerald" },
};

export const VIEW_META: Record<OpsView, { title: string; endpoint: string }> = {
  overview: { title: "Platform overview", endpoint: "GET /api/overview" },
  delivery: {
    title: "Delivery & polling diagnostics",
    endpoint: "GET /internal/operator/delivery/",
  },
  workspaces: {
    title: "Workspaces & tenants",
    endpoint: "GET /internal/operator/workspaces/",
  },
  billing: {
    title: "Billing & refunds",
    endpoint: "GET /internal/operator/billing/",
  },
  support: {
    title: "Support inbox",
    endpoint: "GET /internal/operator/support/",
  },
  incidents: {
    title: "Incidents & maintenance",
    endpoint: "GET /internal/operator/incidents/",
  },
  audit: {
    title: "Operator audit log",
    endpoint: "GET /internal/operator/audit/",
  },
  system: {
    title: "Service health & backups",
    endpoint: "GET /status/ + R2 marker",
  },
};
