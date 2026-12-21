'use client';

import React from 'react';
import { numFmt } from './ops-format';
import { Panel, StatusPill } from './ops-primitives';
import type { WorkspaceRow } from './ops-types';

export function OpsWorkspacesSection({
  workspaces,
  wsSearch,
  wsPlan,
  wsStatus,
  onSearchChange,
  onPlanChange,
  onStatusChange,
  onSelectWorkspace,
}: {
  workspaces: WorkspaceRow[];
  wsSearch: string;
  wsPlan: 'all' | 'free' | 'flex' | 'team';
  wsStatus: 'all' | 'active' | 'near_limit' | 'suspended';
  onSearchChange: (value: string) => void;
  onPlanChange: (value: 'all' | 'free' | 'flex' | 'team') => void;
  onStatusChange: (value: 'all' | 'active' | 'near_limit' | 'suspended') => void;
  onSelectWorkspace: (slug: string) => void;
}) {
  const filteredWorkspaces = workspaces;
  const setWsSearch = onSearchChange;
  const setWsPlan = onPlanChange;
  const setWsStatus = onStatusChange;
  const setSelectedWsSlug = onSelectWorkspace;
  return (
    <Panel>
      <div className="flex flex-wrap gap-2 border-b border-zinc-800 bg-[#0c0c0e] p-3">
        <input
          type="search"
          value={wsSearch}
          onChange={e => setWsSearch(e.target.value)}
          placeholder="Search workspace name, slug or owner email..."
          className="min-w-55 flex-1 rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-1.5 font-mono text-xs text-zinc-100 placeholder:text-zinc-500 focus:border-orange-500 focus:outline-none"
        />
        <select value={wsPlan} onChange={e => setWsPlan(e.target.value as typeof wsPlan)} className="rounded-lg border border-zinc-800 bg-[#09090b] px-2.5 py-1.5 text-xs">
          <option value="all">All plans</option>
          <option value="free">Free</option>
          <option value="flex">Flex</option>
          <option value="team">Team</option>
        </select>
        <select value={wsStatus} onChange={e => setWsStatus(e.target.value as typeof wsStatus)} className="rounded-lg border border-zinc-800 bg-[#09090b] px-2.5 py-1.5 text-xs">
          <option value="all">All statuses</option>
          <option value="active">Active</option>
          <option value="near_limit">Near limit</option>
          <option value="suspended">Suspended</option>
        </select>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-left">
          <thead>
            <tr className="border-b border-zinc-800 bg-[#0c0c0e] font-mono text-[10px] uppercase tracking-wider text-zinc-500">
              <th className="px-4 py-2.5">Workspace (click to manage)</th>
              <th className="px-4 py-2.5">Plan</th>
              <th className="px-4 py-2.5 text-right">Accepted</th>
              <th className="min-w-40 px-4 py-2.5">Quota</th>
              <th className="px-4 py-2.5">Destinations</th>
              <th className="px-4 py-2.5">Status</th>
            </tr>
          </thead>
          <tbody>
            {filteredWorkspaces.map(w => {
              const pct = Math.min(100, Math.round((w.accepted / Math.max(1, w.quota)) * 100));
              return (
                <tr
                  key={w.slug}
                  onClick={() => setSelectedWsSlug(w.slug)}
                  className="cursor-pointer border-b border-zinc-800/70 text-[12.5px] last:border-b-0 hover:bg-orange-400/6"
                >
                  <td className="px-4 py-2.5">
                    <div className="font-medium text-zinc-100">{w.name}</div>
                    <div className="font-mono text-[11px] text-zinc-500">{w.slug} · {w.owner}</div>
                  </td>
                  <td className="px-4 py-2.5"><StatusPill tone={w.plan === 'team' ? 'indigo' : 'default'}>{w.plan}</StatusPill></td>
                  <td className="px-4 py-2.5 text-right font-mono">{numFmt.format(w.accepted)}</td>
                  <td className="px-4 py-2.5">
                    <div className="grid gap-1">
                      <div className="h-1.5 overflow-hidden rounded-full bg-zinc-800">
                        <div className={`h-full rounded-full ${pct >= 90 ? 'bg-rose-400' : pct >= 75 ? 'bg-amber-400' : 'bg-emerald-400'}`} style={{ width: `${pct}%` }} />
                      </div>
                      <span className="font-mono text-[10px] text-zinc-500">{pct}% of {numFmt.format(w.quota)}</span>
                    </div>
                  </td>
                  <td className="px-4 py-2.5 font-mono text-zinc-300">{w.dest}</td>
                  <td className="px-4 py-2.5">
                    <StatusPill tone={w.status === 'active' ? 'emerald' : w.status === 'near_limit' ? 'amber' : 'rose'}>
                      {w.status.replace('_', ' ')}
                    </StatusPill>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
