"use client";

import React, { useEffect, useState } from "react";
import { numFmt } from "./ops-format";
import { StatusPill } from "./ops-primitives";
import type { WorkspaceRow } from "./ops-types";

export function WorkspaceDetailDrawer({
  workspace,
  onClose,
  onToggleSuspend,
  onGrantCredits,
  onOverrideQuota,
  onToggleDestinationPause,
}: {
  workspace: WorkspaceRow;
  onClose: () => void;
  onToggleSuspend: (slug: string, reason: string) => void;
  onGrantCredits: (slug: string, amount: number, reason: string) => void;
  onOverrideQuota: (slug: string, newQuota: number, reason: string) => void;
  onToggleDestinationPause: (
    slug: string,
    destId: string,
    reason: string,
  ) => void;
}) {
  const [reason, setReason] = useState("");
  const [reasonError, setReasonError] = useState<string | null>(null);
  const [confirmSuspend, setConfirmSuspend] = useState(false);
  const [creditInput, setCreditInput] = useState("10000");
  const [quotaInput, setQuotaInput] = useState(String(workspace.quota));

  useEffect(() => {
    setQuotaInput(String(workspace.quota));
    setReason("");
    setReasonError(null);
    setConfirmSuspend(false);
  }, [workspace.slug, workspace.quota]);

  const pct = Math.min(
    100,
    Math.round((workspace.accepted / Math.max(1, workspace.quota)) * 100),
  );
  const requireReason = (): string | null => {
    const trimmed = reason.trim();
    if (trimmed.length < 4) {
      setReasonError(
        "Enter a brief reason or ticket reference (at least 4 characters).",
      );
      return null;
    }
    setReasonError(null);
    return trimmed;
  };

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/65"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="flex h-full w-full max-w-lg flex-col border-l border-zinc-800 bg-[#0c0c0e] shadow-2xl">
        <div className="flex items-start justify-between gap-3 border-b border-zinc-800 bg-[#111113] p-4">
          <div className="grid gap-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="m-0 text-base font-semibold text-zinc-100">
                {workspace.name}
              </h2>
              <StatusPill
                tone={workspace.plan === "team" ? "indigo" : "default"}
              >
                {workspace.plan}
              </StatusPill>
              <StatusPill
                tone={
                  workspace.status === "active"
                    ? "emerald"
                    : workspace.status === "near_limit"
                      ? "amber"
                      : "rose"
                }
              >
                {workspace.status.replace("_", " ")}
              </StatusPill>
            </div>
            <span className="font-mono text-xs text-zinc-500">
              {workspace.slug} · {workspace.owner}
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md border border-zinc-700 bg-zinc-900 px-2.5 py-1 text-xs text-zinc-200 hover:bg-zinc-800"
          >
            Close
          </button>
        </div>

        <div className="grid flex-1 content-start gap-4 overflow-y-auto p-4">
          {/* Usage summary */}
          <div className="grid gap-2 rounded-xl border border-zinc-800 bg-[#111113] p-3.5 text-xs">
            <span className="font-mono text-[10px] uppercase tracking-wider text-zinc-500">
              Usage &amp; Entitlements
            </span>
            <div className="flex justify-between">
              <span className="text-zinc-400">Accepted (period)</span>
              <span className="font-mono">
                {numFmt.format(workspace.accepted)}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-zinc-400">Monthly quota</span>
              <span className="font-mono">
                {numFmt.format(workspace.quota)}
              </span>
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-zinc-800">
              <div
                className={`h-full rounded-full ${pct >= 90 ? "bg-rose-400" : pct >= 75 ? "bg-amber-400" : "bg-emerald-400"}`}
                style={{ width: `${pct}%` }}
              />
            </div>
            <div className="flex justify-between">
              <span className="text-zinc-400">Flex credit balance</span>
              <span className="font-mono">
                {numFmt.format(workspace.flexCredits)}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-zinc-400">Projects</span>
              <span className="font-mono">{workspace.projects.join(", ")}</span>
            </div>
          </div>

          {/* Destinations */}
          <div className="grid gap-2 rounded-xl border border-zinc-800 bg-[#111113] p-3.5 text-xs">
            <span className="font-mono text-[10px] uppercase tracking-wider text-zinc-500">
              Destinations
            </span>
            {workspace.destinations.map((d) => (
              <div
                key={d.id}
                className="flex items-center justify-between gap-2 rounded-lg border border-zinc-800 bg-[#09090b] p-2.5"
              >
                <div className="grid min-w-0 gap-0.5">
                  <span className="truncate font-mono text-[11.5px] text-zinc-200">
                    {d.label}
                  </span>
                  <span className="font-mono text-[10px] uppercase text-zinc-500">
                    {d.transport} · {d.status}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    const r = requireReason();
                    if (r) onToggleDestinationPause(workspace.slug, d.id, r);
                  }}
                  className={`rounded-md border px-2 py-1 text-[11px] font-medium ${
                    d.status === "active"
                      ? "border-amber-500/35 bg-amber-500/12 text-amber-300 hover:bg-amber-500/20"
                      : "border-emerald-500/35 bg-emerald-500/12 text-emerald-300 hover:bg-emerald-500/20"
                  }`}
                >
                  {d.status === "active" ? "Safety pause" : "Resume"}
                </button>
              </div>
            ))}
          </div>

          {/* Operator Actions */}
          <div className="grid gap-3 rounded-xl border border-zinc-800 bg-[#111113] p-3.5 text-xs">
            <div className="flex items-center justify-between">
              <span className="font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                Operator Controls (logged to Audit Log)
              </span>
            </div>

            <label className="grid gap-1">
              <span className="text-zinc-400">Reason / ticket ref</span>
              <input
                type="text"
                value={reason}
                onChange={(e) => {
                  setReason(e.target.value);
                  if (reasonError) setReasonError(null);
                }}
                placeholder="Required — e.g., Approved courtesy credits for HS-4809"
                className="rounded-lg border border-zinc-800 bg-[#09090b] px-2.5 py-1.5 text-xs text-zinc-100 placeholder:text-zinc-500 focus:border-indigo-500 focus:outline-none"
              />
              {reasonError && (
                <span className="text-[11px] text-rose-300">{reasonError}</span>
              )}
            </label>

            <div className="grid grid-cols-[minmax(0,1fr)_auto] items-end gap-2">
              <label className="grid gap-1">
                <span className="text-zinc-400">Grant manual Flex credits</span>
                <input
                  type="number"
                  min={1}
                  value={creditInput}
                  onChange={(e) => setCreditInput(e.target.value)}
                  className="rounded-lg border border-zinc-800 bg-[#09090b] px-2.5 py-1.5 font-mono text-xs text-zinc-100"
                />
              </label>
              <button
                type="button"
                onClick={() => {
                  const r = requireReason();
                  const n = Number(creditInput);
                  if (r && Number.isFinite(n) && n > 0)
                    onGrantCredits(workspace.slug, Math.round(n), r);
                }}
                className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500"
              >
                Grant credits
              </button>
            </div>

            <div className="grid grid-cols-[minmax(0,1fr)_auto] items-end gap-2">
              <label className="grid gap-1">
                <span className="text-zinc-400">Override monthly quota</span>
                <input
                  type="number"
                  min={1000}
                  step={5000}
                  value={quotaInput}
                  onChange={(e) => setQuotaInput(e.target.value)}
                  className="rounded-lg border border-zinc-800 bg-[#09090b] px-2.5 py-1.5 font-mono text-xs text-zinc-100"
                />
              </label>
              <button
                type="button"
                onClick={() => {
                  const r = requireReason();
                  const n = Number(quotaInput);
                  if (r && Number.isFinite(n) && n >= 1000)
                    onOverrideQuota(workspace.slug, Math.round(n), r);
                }}
                className="rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-200 hover:bg-zinc-800"
              >
                Save quota
              </button>
            </div>

            <div className="grid gap-2 border-t border-zinc-800 pt-3">
              {!confirmSuspend ? (
                <button
                  type="button"
                  onClick={() => {
                    if (requireReason()) setConfirmSuspend(true);
                  }}
                  className={`w-full rounded-lg border px-3 py-2 text-xs font-medium ${
                    workspace.status === "suspended"
                      ? "border-emerald-500/35 bg-emerald-500/12 text-emerald-300 hover:bg-emerald-500/20"
                      : "border-rose-500/35 bg-rose-500/12 text-rose-300 hover:bg-rose-500/20"
                  }`}
                >
                  {workspace.status === "suspended"
                    ? "Restore workspace access"
                    : "Suspend workspace"}
                </button>
              ) : (
                <div className="grid gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 p-2.5">
                  <span className="text-[11.5px] text-rose-200">
                    Confirm{" "}
                    {workspace.status === "suspended"
                      ? "restoring"
                      : "suspending"}{" "}
                    <strong>{workspace.slug}</strong>? This logs to Audit Log
                    immediately.
                  </span>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      onClick={() => {
                        const r = requireReason();
                        if (r) {
                          onToggleSuspend(workspace.slug, r);
                          setConfirmSuspend(false);
                        }
                      }}
                      className="flex-1 rounded-md bg-rose-600 px-2.5 py-1.5 text-[11px] font-medium text-white hover:bg-rose-500"
                    >
                      Confirm
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmSuspend(false)}
                      className="rounded-md border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-[11px] text-zinc-200 hover:bg-zinc-800"
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
