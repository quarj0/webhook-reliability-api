'use client';

import React from 'react';
import { StatusPill, VIEW_META } from './ops-primitives';
import type { OpsView, PeriodDays } from './ops-types';

export function OpsTopbar({
  view,
  days,
  reportReady,
  environmentLabel,
  autoRefresh,
  onToggleSidebar,
  onChangeDays,
  onToggleAutoRefresh,
  onRefresh,
  onExportCsv,
}: {
  view: OpsView;
  days: PeriodDays;
  reportReady: boolean;
  environmentLabel: string;
  autoRefresh: boolean;
  onToggleSidebar: () => void;
  onChangeDays: (days: PeriodDays) => void;
  onToggleAutoRefresh: () => void;
  onRefresh: () => void;
  onExportCsv: () => void;
}) {
  const setSidebarOpen = (fn: (v: boolean) => boolean) => {
    void fn;
    onToggleSidebar();
  };
  const refresh = (d: PeriodDays) => onChangeDays(d);
  const setAutoRefresh = (fn: (v: boolean) => boolean) => {
    void fn;
    onToggleAutoRefresh();
  };
  const exportCsv = onExportCsv;

  return (
        <header className="sticky top-0 z-20 flex flex-wrap items-center justify-between gap-2.5 border-b border-zinc-800 bg-[#09090b]/90 px-5 py-2.5 backdrop-blur">
          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={() => setSidebarOpen(v => !v)}
              className="grid h-8 w-8 place-items-center rounded-lg border border-zinc-800 bg-[#111113] text-sm md:hidden"
              aria-label="Toggle navigation"
            >
              ☰
            </button>
            <h1 className="m-0 text-[15px] font-semibold tracking-tight">{VIEW_META[view].title}</h1>
            <StatusPill tone={reportReady ? 'emerald' : 'amber'}>{environmentLabel} · {reportReady ? (view==='delivery'?'Live overview':'Live report') : 'Report unavailable'}</StatusPill>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex rounded-lg border border-zinc-800 bg-[#111113] p-0.5">
              {([1, 7, 30] as PeriodDays[]).map(d => (
                <button
                  key={d}
                  type="button"
                  onClick={() => void refresh(d)}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium ${
                    days === d ? 'bg-zinc-800 text-zinc-100' : 'text-zinc-400 hover:text-zinc-200'
                  }`}
                >
                  {d === 1 ? 'Today' : `${d} days`}
                </button>
              ))}
            </div>
            <button
              type="button"
              onClick={() => setAutoRefresh(v => !v)}
              className={`rounded-lg border px-2.5 py-1.5 text-xs font-medium ${
                autoRefresh
                  ? 'border-emerald-500/35 bg-emerald-500/12 text-emerald-300'
                  : 'border-zinc-800 bg-[#111113] text-zinc-300'
              }`}
            >
              {autoRefresh ? 'Auto 60s' : 'Auto off'}
            </button>
            <button
              type="button"
              onClick={onRefresh}
              className="rounded-lg border border-zinc-800 bg-[#111113] px-2.5 py-1.5 text-xs font-medium text-zinc-200 hover:bg-zinc-900"
            >
              Refresh
            </button>
            <button
              type="button"
              onClick={exportCsv}
              disabled={!reportReady}
              className="rounded-lg border border-zinc-800 bg-[#111113] px-2.5 py-1.5 text-xs font-medium text-zinc-200 hover:bg-zinc-900 disabled:cursor-not-allowed disabled:opacity-40"
            >
              Export CSV
            </button>
          </div>
        </header>
  );
}
