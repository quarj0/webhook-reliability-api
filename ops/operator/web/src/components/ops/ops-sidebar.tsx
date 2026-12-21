"use client";

import React from "react";
import type { OpsOverviewSnapshot, OpsView } from "./ops-types";
import type { OpsNavSection } from "./use-ops-state";

export function OpsSidebar({
  view,
  sidebarOpen,
  navItems,
  operations,
  activeIncidentCount,
  globalHealthOk,
  backupAgeMin,
  onSelectView,
  onClose,
}: {
  view: OpsView;
  sidebarOpen: boolean;
  navItems: OpsNavSection[];
  operations: OpsOverviewSnapshot["operations"] | null;
  activeIncidentCount: number | null;
  globalHealthOk: boolean;
  backupAgeMin: number | null;
  onSelectView: (view: OpsView) => void;
  onClose: () => void;
}) {
  const setView = onSelectView;
  const setSidebarOpen = (open: boolean) => {
    if (!open) onClose();
  };

  return (
    <>
      {sidebarOpen && (
        <div
          className="fixed inset-0 z-30 bg-black/65 md:hidden"
          onClick={onClose}
        />
      )}
      <aside
        className={`fixed inset-y-0 left-0 z-40 flex w-60 shrink-0 flex-col border-r border-zinc-800 bg-[#0c0c0e] transition-transform md:sticky md:top-0 md:h-screen md:translate-x-0 ${
          sidebarOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div className="flex h-14 items-center justify-between border-b border-zinc-800 px-4">
          <div className="flex items-center gap-2.5 text-sm font-bold tracking-tight">
            <span className="grid h-6 w-6 place-items-center rounded-md bg-linear-to-br from-indigo-500 to-indigo-600 text-xs font-extrabold text-white shadow">
              H
            </span>
            <span>Hookstride</span>
          </div>
          <span className="rounded border border-indigo-500/35 bg-indigo-500/15 px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-indigo-200">
            Ops
          </span>
        </div>

        <div className="mx-3 mt-3 flex items-center justify-between rounded-lg border border-zinc-800 bg-[#111113] px-3 py-2 text-xs">
          <span className="flex items-center gap-2 font-medium">
            <span
              className={`h-2 w-2 rounded-full ${(activeIncidentCount ?? 0) > 0 ? "bg-rose-400" : globalHealthOk ? "bg-emerald-400" : "bg-amber-400"}`}
            />
            {(activeIncidentCount ?? 0) > 0
              ? "Active incident"
              : globalHealthOk
                ? "Service operational"
                : operations?.service.state === "degraded" ? "Degraded" : "Unverified"}
          </span>
          <span className="font-mono text-[11px] text-zinc-500">
            {backupAgeMin != null
              ? `${backupAgeMin}m ago`
              : operations?.backup.state ?? "Unknown"}
          </span>
        </div>

        <nav className="flex-1 overflow-y-auto px-2.5 py-3">
          {navItems.map((section) => (
            <div key={section.group} className="mb-4">
              <div className="px-2 pb-1.5 font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                {section.group}
              </div>
              <div className="grid gap-0.5">
                {section.items.map((item) => {
                  const active = view === item.id;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => {
                        setView(item.id);
                        setSidebarOpen(false);
                      }}
                      className={`flex w-full items-center justify-between rounded-lg border px-2.5 py-2 text-left text-[13px] transition ${
                        active
                          ? "border-indigo-500/35 bg-indigo-500/15 font-medium text-indigo-100"
                          : "border-transparent text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100"
                      }`}
                    >
                      <span>{item.label}</span>
                      <span
                        className={`rounded-full border px-1.5 py-0.2 font-mono text-[10px] ${
                          item.tone === "rose"
                            ? "border-rose-500/35 bg-rose-500/12 text-rose-300"
                            : item.tone === "amber"
                              ? "border-amber-500/35 bg-amber-500/12 text-amber-300"
                              : "border-zinc-800 bg-zinc-900 text-zinc-400"
                        }`}
                      >
                        {item.badge}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </nav>

        <div className="grid gap-1.5 border-t border-zinc-800 p-3 text-xs">
          <a href="/legacy" className="flex items-center justify-between rounded-md border border-indigo-500/35 bg-indigo-500/15 px-2.5 py-1.5 text-indigo-100 hover:bg-indigo-500/25">
            <span>Open live staff console</span><span>↗</span>
          </a>
          <a href="/overview" className="flex items-center justify-between rounded-md border border-zinc-800 bg-[#111113] px-2.5 py-1.5 text-zinc-300 hover:bg-zinc-900">
            <span>Full legacy reports</span><span>↗</span>
          </a>
          <a
            href="https://hookstride.com/dashboard/support"
            target="_blank"
            rel="noreferrer"
            className="flex items-center justify-between rounded-md border border-zinc-800 bg-[#111113] px-2.5 py-1.5 text-zinc-300 hover:bg-zinc-900"
          >
            <span>Customer support page</span>
            <span>↗</span>
          </a>
          <a
            href="https://hookstride.com/status"
            target="_blank"
            rel="noreferrer"
            className="flex items-center justify-between rounded-md border border-zinc-800 bg-[#111113] px-2.5 py-1.5 text-zinc-300 hover:bg-zinc-900"
          >
            <span>Public status</span>
            <span>↗</span>
          </a>
        </div>
      </aside>
    </>
  );
}
