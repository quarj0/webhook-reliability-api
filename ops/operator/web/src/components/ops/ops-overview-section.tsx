'use client';

import React from 'react';
import { dateFmt, numFmt, ghsFmt } from './ops-format';
import { KpiCard, Panel, StatusPill, type Tone } from './ops-primitives';
import type { OpsOverviewSnapshot, OpsView, PeriodDays } from './ops-types';

export interface AttentionItem {
  tone: Tone;
  tag: string;
  msg: string;
  target: OpsView;
  cta: string;
}

export function OpsOverviewSection({
  snapshot,
  days,
  attentionItems,
  openSupportCount,
  flaggedRefundCount,
  maxAccepted,
  onNavigate,
}: {
  snapshot: OpsOverviewSnapshot;
  days: PeriodDays;
  attentionItems: AttentionItem[];
  openSupportCount: number;
  flaggedRefundCount: number;
  maxAccepted: number;
  onNavigate: (view: OpsView) => void;
}) {
  const { delivery, growth, billing } = snapshot;
  const setView = onNavigate;
  return (
    <div className="grid gap-4">
      <Panel>
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 px-4 py-3">
          <div>
            <h2 className="m-0 text-xs font-semibold">Needs attention</h2>
            <p className="m-0 text-xs text-zinc-500">Verified aggregate support, backup and billing signals. Incident and detailed delivery coverage is not connected.</p>
          </div>
          <StatusPill tone={attentionItems.length ? 'amber' : 'default'}>
            {attentionItems.length ? `${attentionItems.length} to review` : 'Partial coverage'}
          </StatusPill>
        </div>
        <div>
          {attentionItems.length === 0 ? (
            <div className="px-4 py-3 font-mono text-xs text-zinc-400">No flags in the available aggregate checks. Additional checks are not connected.</div>
          ) : (
            attentionItems.map(item => (
              <div key={item.tag + item.msg} className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-800/70 px-4 py-2.5 last:border-b-0">
                <div className="flex items-center gap-2.5 text-[13px]">
                  <StatusPill tone={item.tone}>{item.tag}</StatusPill>
                  <span>{item.msg}</span>
                </div>
                <button
                  type="button"
                  onClick={() => setView(item.target)}
                  className="rounded-md border border-zinc-700 bg-zinc-900 px-2.5 py-1 text-xs font-medium text-zinc-200 hover:bg-zinc-800"
                >
                  {item.cta}
                </button>
              </div>
            ))
          )}
        </div>
      </Panel>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard label="Accepted events" value={numFmt.format(delivery.accepted)} meta={`${days}d · Django records only`} />
        <KpiCard label="Delivered" value={numFmt.format(delivery.delivered)} meta={delivery.success_rate == null ? 'No completed events' : `${delivery.success_rate}% success rate`} />
        <KpiCard label="Permanent failures" value={numFmt.format(delivery.failed)} meta={"Retained Django records only"} />
        <KpiCard label="Open support" value={numFmt.format(openSupportCount)} meta={"Open tickets from current API"} />
      </div>

      <Panel>
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 px-4 py-3">
          <div>
            <h3 className="m-0 text-xs font-semibold">Webhook delivery by acceptance date (Django records)</h3>
            <p className="m-0 text-xs text-zinc-500">
              {numFmt.format(delivery.waiting)} waiting · Legacy retained history up to {snapshot.retention_days} days.
            </p>
          </div>
          <div className="flex items-center gap-3 font-mono text-[11px] text-zinc-400">
            <span className="flex items-center gap-1.5"><i className="inline-block h-2.5 w-2.5 rounded-sm bg-indigo-500" />Accepted</span>
            <span className="flex items-center gap-1.5"><i className="inline-block h-2.5 w-2.5 rounded-sm bg-emerald-400" />Delivered</span>
          </div>
        </div>
        <div className="grid gap-2.5 p-4">
          {delivery.daily.map(r => (
            <div key={r.date} className="grid grid-cols-[56px_minmax(0,1fr)_120px] items-center gap-3 text-xs">
              <span className="font-mono text-zinc-400">{dateFmt.format(new Date(`${r.date}T00:00:00Z`))}</span>
              <div className="grid gap-1">
                <div className="h-1.5 overflow-hidden rounded-full bg-zinc-800">
                  <div className="h-full rounded-full bg-indigo-500" style={{ width: `${Math.round((r.accepted / maxAccepted) * 100)}%` }} />
                </div>
                <div className="h-1.5 overflow-hidden rounded-full bg-zinc-800">
                  <div className="h-full rounded-full bg-emerald-400" style={{ width: `${Math.round((r.delivered / maxAccepted) * 100)}%` }} />
                </div>
              </div>
              <span className="text-right font-mono text-[11px] text-zinc-400">
                {numFmt.format(r.accepted)} / {numFmt.format(r.delivered)}
              </span>
            </div>
          ))}
        </div>
      </Panel>

      <div className="grid gap-4 lg:grid-cols-2">
        <Panel>
          <div className="flex items-center justify-between border-b border-zinc-800 px-4 py-3">
            <h2 className="m-0 text-xs font-semibold">Growth</h2>
            <StatusPill>Organic</StatusPill>
          </div>
          <dl className="m-0">
            {[
              ['New user signups', numFmt.format(growth.signups)],
              ['New workspaces', numFmt.format(growth.new_workspaces)],
              ['Workspaces sending events', numFmt.format(growth.active_workspaces)],
              ['Activated new workspaces', `${numFmt.format(growth.activated_workspaces)} / ${numFmt.format(growth.new_workspaces)}`],
            ].map(([k, v]) => (
              <div key={k} className="flex justify-between border-b border-zinc-800/70 px-4 py-2.5 text-[13px] last:border-b-0">
                <dt className="text-zinc-400">{k}</dt>
                <dd className="m-0 font-mono font-semibold tabular-nums">{v}</dd>
              </div>
            ))}
          </dl>
        </Panel>

        <Panel>
          <div className="flex items-center justify-between border-b border-zinc-800 px-4 py-3">
            <h2 className="m-0 text-xs font-semibold">Billing snapshot</h2>
            <StatusPill tone="indigo">GHS</StatusPill>
          </div>
          <dl className="m-0">
            {[
              ['Confirmed charges', ghsFmt.format(billing.charges_minor / 100)],
              ['Processed refunds', ghsFmt.format(billing.refunds_minor / 100)],
              ['Refunds flagged for review', numFmt.format(flaggedRefundCount)],
              ['Team passes expiring (7d)', numFmt.format(billing.team_expiring)],
              ['Flex credits remaining', numFmt.format(billing.flex_remaining)],
            ].map(([k, v]) => (
              <div key={k} className="flex justify-between border-b border-zinc-800/70 px-4 py-2.5 text-[13px] last:border-b-0">
                <dt className="text-zinc-400">{k}</dt>
                <dd className="m-0 font-mono font-semibold tabular-nums">{v}</dd>
              </div>
            ))}
          </dl>
        </Panel>
      </div>
    </div>
  );
}
