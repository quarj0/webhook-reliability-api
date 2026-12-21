'use client';

import React from 'react';
import { ghsFmt, numFmt } from './ops-format';
import { KpiCard, Panel, StatusPill } from './ops-primitives';
import type { ExpiringPassRow, OpsOverviewSnapshot, PeriodDays, RefundReviewRow, RefundStatus } from './ops-types';

export function OpsBillingSection({
  billing,
  days,
  flaggedRefundCount,
  refunds,
  refundNote,
  confirmRefundRef,
  expiringPasses,
  onRefundNoteChange,
  onConfirmRefundRefChange,
  onRefundDecision,
}: {
  billing: OpsOverviewSnapshot['billing'];
  days: PeriodDays;
  flaggedRefundCount: number;
  refunds: RefundReviewRow[];
  refundNote: string;
  confirmRefundRef: string | null;
  expiringPasses: ExpiringPassRow[];
  onRefundNoteChange: (value: string) => void;
  onConfirmRefundRefChange: (ref: string | null) => void;
  onRefundDecision: (ref: string, status: RefundStatus) => void;
}) {
  const PREVIEW_EXPIRING = expiringPasses;
  const setRefundNote = onRefundNoteChange;
  const setConfirmRefundRef = onConfirmRefundRefChange;
  const handleRefundDecision = onRefundDecision;
  return (
    <div className="grid gap-4">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard label="Confirmed charges" value={ghsFmt.format(billing.charges_minor / 100)} meta={`${days}d period`} />
        <KpiCard label="Processed refunds" value={ghsFmt.format(billing.refunds_minor / 100)} meta="Local record updated" />
        <KpiCard label="Flagged refunds" value={numFmt.format(flaggedRefundCount)} meta="Needs operator review" />
        <KpiCard label="Flex credits pool" value={numFmt.format(billing.flex_remaining)} meta="Active projects" />
      </div>

      <Panel>
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 px-4 py-3">
          <h2 className="m-0 text-xs font-semibold">Refund review queue</h2>
          <input
            type="text"
            value={refundNote}
            onChange={e => setRefundNote(e.target.value)}
            placeholder="Optional note before Approve / Reviewed / Dismiss..."
            className="w-full max-w-xs rounded-lg border border-zinc-800 bg-[#09090b] px-2.5 py-1 text-xs text-zinc-100 placeholder:text-zinc-500"
          />
        </div>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-[12.5px]">
            <thead>
              <tr className="border-b border-zinc-800 bg-[#0c0c0e] font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                <th className="px-4 py-2.5">Workspace</th>
                <th className="px-4 py-2.5">Reference</th>
                <th className="px-4 py-2.5 text-right">Amount</th>
                <th className="px-4 py-2.5">Reason / Note</th>
                <th className="px-4 py-2.5">Status</th>
                <th className="px-4 py-2.5 text-right">Actions</th>
              </tr>
            </thead>
            <tbody>
              {refunds.map(r => (
                <tr key={r.ref} className="border-b border-zinc-800/70 last:border-b-0">
                  <td className="px-4 py-2.5">{r.ws}</td>
                  <td className="px-4 py-2.5 font-mono text-zinc-300">{r.ref}</td>
                  <td className="px-4 py-2.5 text-right font-mono">{ghsFmt.format(r.amount / 100)}</td>
                  <td className="px-4 py-2.5">
                    <div className="text-zinc-200">{r.reason}</div>
                    {r.note && <div className="font-mono text-[10.5px] text-zinc-500">{r.note} ({r.updatedAt})</div>}
                  </td>
                  <td className="px-4 py-2.5">
                    <StatusPill tone={r.status === 'flagged' ? 'rose' : r.status === 'approved' ? 'emerald' : 'indigo'}>
                      {r.status}
                    </StatusPill>
                  </td>
                  <td className="px-4 py-2.5 text-right">
                    <div className="inline-flex gap-1.5">
                      {confirmRefundRef === r.ref ? (
                        <button
                          type="button"
                          onClick={() => {
                            handleRefundDecision(r.ref, 'approved');
                            setConfirmRefundRef(null);
                          }}
                          className="rounded-md bg-emerald-600 px-2 py-1 text-[11px] font-medium text-white hover:bg-emerald-500"
                        >
                          Confirm
                        </button>
                      ) : (
                        <button
                          type="button"
                          disabled={r.status === 'approved'}
                          onClick={() => setConfirmRefundRef(r.ref)}
                          className="rounded-md border border-emerald-500/35 bg-emerald-500/12 px-2 py-1 text-[11px] font-medium text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-40"
                        >
                          Approve
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={r.status === 'reviewed'}
                        onClick={() => handleRefundDecision(r.ref, 'reviewed')}
                        className="rounded-md border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-200 hover:bg-zinc-800 disabled:opacity-40"
                      >
                        Reviewed
                      </button>
                      <button
                        type="button"
                        disabled={r.status === 'dismissed'}
                        onClick={() => handleRefundDecision(r.ref, 'dismissed')}
                        className="rounded-md border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-400 hover:bg-zinc-800 disabled:opacity-40"
                      >
                        Dismiss
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>

      <Panel>
        <div className="flex items-center justify-between border-b border-zinc-800 px-4 py-3">
          <h2 className="m-0 text-xs font-semibold">Team passes expiring within 7 days</h2>
          <StatusPill tone="amber">{PREVIEW_EXPIRING.length} expiring</StatusPill>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-[12.5px]">
            <thead>
              <tr className="border-b border-zinc-800 bg-[#0c0c0e] font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                <th className="px-4 py-2">Workspace</th>
                <th className="px-4 py-2">Expires</th>
                <th className="px-4 py-2 text-right">24h Events</th>
                <th className="px-4 py-2">Renewal Risk</th>
              </tr>
            </thead>
            <tbody>
              {PREVIEW_EXPIRING.map(x => (
                <tr key={x.ws} className="border-b border-zinc-800/70 last:border-b-0">
                  <td className="px-4 py-2.5">{x.ws}</td>
                  <td className="px-4 py-2.5 font-mono text-zinc-300">{x.expires}</td>
                  <td className="px-4 py-2.5 text-right font-mono">{numFmt.format(x.ev24h)}</td>
                  <td className="px-4 py-2.5">
                    <StatusPill tone={x.risk === 'High' ? 'rose' : x.risk === 'Medium' ? 'amber' : 'emerald'}>{x.risk}</StatusPill>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  );
}
