'use client';

import React from 'react';
import { Panel } from './ops-primitives';
import type { AuditCategory, AuditLogEntry } from './ops-types';

export function OpsAuditSection({
  entries,
  auditSearch,
  auditCat,
  onSearchChange,
  onCategoryChange,
}: {
  entries: AuditLogEntry[];
  auditSearch: string;
  auditCat: 'all' | AuditCategory;
  onSearchChange: (v: string) => void;
  onCategoryChange: (v: 'all' | AuditCategory) => void;
}) {
  const filteredAudit = entries;
  const setAuditSearch = onSearchChange;
  const setAuditCat = onCategoryChange;
  return (
    <Panel>
      <div className="flex flex-wrap gap-2 border-b border-zinc-800 bg-[#0c0c0e] p-3">
        <input
          type="search"
          value={auditSearch}
          onChange={e => setAuditSearch(e.target.value)}
          placeholder="Search action, target, reason or actor..."
          className="min-w-55 flex-1 rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-1.5 font-mono text-xs text-zinc-100 placeholder:text-zinc-500"
        />
        <select value={auditCat} onChange={e => setAuditCat(e.target.value as typeof auditCat)} className="rounded-lg border border-zinc-800 bg-[#09090b] px-2.5 py-1.5 text-xs">
          <option value="all">All categories</option>
          <option value="support">Support</option>
          <option value="workspace">Workspace</option>
          <option value="billing">Billing</option>
          <option value="delivery">Delivery</option>
          <option value="incident">Incident</option>
          <option value="maintenance">Maintenance</option>
        </select>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-left text-[12.5px]">
          <thead>
            <tr className="border-b border-zinc-800 bg-[#0c0c0e] font-mono text-[10px] uppercase tracking-wider text-zinc-500">
              <th className="px-4 py-2.5">Timestamp (UTC)</th>
              <th className="px-4 py-2.5">Actor</th>
              <th className="px-4 py-2.5">Action</th>
              <th className="px-4 py-2.5">Target</th>
              <th className="px-4 py-2.5">Reason</th>
            </tr>
          </thead>
          <tbody>
            {filteredAudit.map(entry => (
              <tr key={entry.id} className="border-b border-zinc-800/70 last:border-b-0">
                <td className="whitespace-nowrap px-4 py-2.5 font-mono text-[11px] text-zinc-400">{entry.timestamp}</td>
                <td className="px-4 py-2.5">{entry.actor}</td>
                <td className="px-4 py-2.5 font-mono text-xs text-indigo-200">{entry.action}</td>
                <td className="px-4 py-2.5 font-mono text-xs text-zinc-200">{entry.target}</td>
                <td className="px-4 py-2.5 text-xs text-zinc-400">{entry.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
