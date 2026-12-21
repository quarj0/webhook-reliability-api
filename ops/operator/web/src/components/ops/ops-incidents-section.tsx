'use client';

import React from 'react';
import { Panel, StatusPill } from './ops-primitives';
import type { IncidentRow, IncidentSeverity, IncidentStatus, MaintenanceRow } from './ops-types';

export function OpsIncidentsSection({
  incidents,
  maintenances,
  incTitle,
  incComponent,
  incSeverity,
  incMessage,
  incUpdateDrafts,
  mntTitle,
  mntComponent,
  mntStart,
  mntEnd,
  mntError,
  mntMessage,
  onIncTitleChange,
  onIncComponentChange,
  onIncSeverityChange,
  onIncMessageChange,
  onIncUpdateDraftsChange,
  onCreateIncident,
  onAddIncidentUpdate,
  onResolveIncident,
  onMntTitleChange,
  onMntComponentChange,
  onMntStartChange,
  onMntEndChange,
  onMntErrorChange,
  onMntMessageChange,
  onCreateMaintenance,
  onCompleteMaintenance,
}: {
  incidents: IncidentRow[];
  maintenances: MaintenanceRow[];
  incTitle: string;
  incComponent: string;
  incSeverity: IncidentSeverity;
  incMessage: string;
  incUpdateDrafts: Record<string, { status: IncidentStatus; message: string }>;
  mntTitle: string;
  mntComponent: string;
  mntStart: string;
  mntEnd: string;
  mntError: string | null;
  mntMessage: string;
  onIncTitleChange: (v: string) => void;
  onIncComponentChange: (v: string) => void;
  onIncSeverityChange: (v: IncidentSeverity) => void;
  onIncMessageChange: (v: string) => void;
  onIncUpdateDraftsChange: React.Dispatch<React.SetStateAction<Record<string, { status: IncidentStatus; message: string }>>>;
  onCreateIncident: (e: React.FormEvent) => void;
  onAddIncidentUpdate: (id: string) => void;
  onResolveIncident: (id: string) => void;
  onMntTitleChange: (v: string) => void;
  onMntComponentChange: (v: string) => void;
  onMntStartChange: (v: string) => void;
  onMntEndChange: (v: string) => void;
  onMntErrorChange: (v: string | null) => void;
  onMntMessageChange: (v: string) => void;
  onCreateMaintenance: (e: React.FormEvent) => void;
  onCompleteMaintenance: (id: string) => void;
}) {
  const setIncTitle = onIncTitleChange;
  const setIncComponent = onIncComponentChange;
  const setIncSeverity = onIncSeverityChange;
  const setIncMessage = onIncMessageChange;
  const setIncUpdateDrafts = onIncUpdateDraftsChange;
  const handleCreateIncident = onCreateIncident;
  const handleAddIncidentUpdate = onAddIncidentUpdate;
  const handleResolveIncident = onResolveIncident;
  const setMntTitle = onMntTitleChange;
  const setMntComponent = onMntComponentChange;
  const setMntStart = onMntStartChange;
  const setMntEnd = onMntEndChange;
  const setMntError = onMntErrorChange;
  const setMntMessage = onMntMessageChange;
  const handleCreateMaintenance = onCreateMaintenance;
  const handleCompleteMaintenance = onCompleteMaintenance;
  return (
    <div className="grid gap-4 lg:grid-cols-[360px_minmax(0,1fr)]">
      <div className="grid content-start gap-4">
        <Panel className="p-4">
          <div className="mb-3 flex items-center justify-between gap-2">
            <h2 className="m-0 text-xs font-semibold">Publish manual incident</h2>
            <StatusPill tone="indigo">Ops console</StatusPill>
          </div>
          <form onSubmit={handleCreateIncident} className="grid gap-3 text-xs">
            <label className="grid gap-1">
              <span className="text-zinc-400">Title</span>
              <input
                type="text"
                required
                value={incTitle}
                onChange={e => setIncTitle(e.target.value)}
                placeholder="e.g., Delayed webhook deliveries in eu-west"
                className="rounded-lg border border-zinc-800 bg-[#09090b] px-2.5 py-1.5 text-zinc-100 placeholder:text-zinc-500"
              />
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label className="grid gap-1">
                <span className="text-zinc-400">Component</span>
                <select value={incComponent} onChange={e => setIncComponent(e.target.value)} className="rounded-lg border border-zinc-800 bg-[#09090b] px-2 py-1.5">
                  <option>Delivery pipeline</option>
                  <option>Polling API</option>
                  <option>Dashboard</option>
                  <option>Billing</option>
                </select>
              </label>
              <label className="grid gap-1">
                <span className="text-zinc-400">Severity</span>
                <select value={incSeverity} onChange={e => setIncSeverity(e.target.value as IncidentSeverity)} className="rounded-lg border border-zinc-800 bg-[#09090b] px-2 py-1.5">
                  <option value="minor">Minor</option>
                  <option value="major">Major</option>
                  <option value="critical">Critical</option>
                </select>
              </label>
            </div>
            <label className="grid gap-1">
              <span className="text-zinc-400">Initial status message</span>
              <textarea
                required
                rows={2}
                value={incMessage}
                onChange={e => setIncMessage(e.target.value)}
                placeholder="What users see on hookstride.com/status..."
                className="rounded-lg border border-zinc-800 bg-[#09090b] p-2.5 text-zinc-100 placeholder:text-zinc-500"
              />
            </label>
            <button type="submit" className="rounded-lg bg-rose-600 px-3 py-2 font-medium text-white hover:bg-rose-500">
              Publish incident banner
            </button>
          </form>
        </Panel>

        <Panel className="p-4">
          <div className="mb-3 flex items-center justify-between gap-2">
            <h2 className="m-0 text-xs font-semibold">Publish maintenance window</h2>
            <StatusPill tone="amber">Scheduled</StatusPill>
          </div>
          <form onSubmit={handleCreateMaintenance} className="grid gap-3 text-xs">
            <label className="grid gap-1">
              <span className="text-zinc-400">Title</span>
              <input
                type="text"
                required
                value={mntTitle}
                onChange={e => setMntTitle(e.target.value)}
                placeholder="e.g., PostgreSQL maintenance upgrade"
                className="rounded-lg border border-zinc-800 bg-[#09090b] px-2.5 py-1.5 text-zinc-100 placeholder:text-zinc-500"
              />
            </label>
            <label className="grid gap-1">
              <span className="text-zinc-400">Component</span>
              <select value={mntComponent} onChange={e => setMntComponent(e.target.value)} className="rounded-lg border border-zinc-800 bg-[#09090b] px-2 py-1.5">
                <option>Database</option>
                <option>Delivery pipeline</option>
                <option>Polling API</option>
                <option>Dashboard</option>
              </select>
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label className="grid gap-1">
                <span className="text-zinc-400">Start (UTC)</span>
                <input
                  type="datetime-local"
                  value={mntStart}
                  onChange={e => { setMntStart(e.target.value); setMntError(null); }}
                  className="rounded-lg border border-zinc-800 bg-[#09090b] px-2 py-1.5 font-mono text-[11px] text-zinc-100"
                />
              </label>
              <label className="grid gap-1">
                <span className="text-zinc-400">End (UTC)</span>
                <input
                  type="datetime-local"
                  value={mntEnd}
                  onChange={e => { setMntEnd(e.target.value); setMntError(null); }}
                  className="rounded-lg border border-zinc-800 bg-[#09090b] px-2 py-1.5 font-mono text-[11px] text-zinc-100"
                />
              </label>
            </div>
            {mntError && <span className="text-[11px] text-rose-300">{mntError}</span>}
            <label className="grid gap-1">
              <span className="text-zinc-400">Customer notice</span>
              <textarea
                required
                rows={2}
                value={mntMessage}
                onChange={e => setMntMessage(e.target.value)}
                placeholder="Describe expected impact during the window..."
                className="rounded-lg border border-zinc-800 bg-[#09090b] p-2.5 text-zinc-100 placeholder:text-zinc-500"
              />
            </label>
            <button type="submit" className="rounded-lg bg-amber-600 px-3 py-2 font-medium text-white hover:bg-amber-500">
              Publish maintenance
            </button>
          </form>
        </Panel>
      </div>

      <div className="grid content-start gap-4">
        <div className="grid gap-3">
          <div className="flex items-center justify-between">
            <h3 className="m-0 text-xs font-semibold uppercase tracking-wider text-zinc-400">Scheduled Maintenance</h3>
            <span className="font-mono text-[11px] text-zinc-500">{maintenances.length} total</span>
          </div>
          {maintenances.map(m => (
            <Panel key={m.id} className="p-4">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="grid gap-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs text-zinc-400">{m.id}</span>
                    <strong className="text-sm text-zinc-100">{m.title}</strong>
                    <StatusPill tone={m.status === 'completed' ? 'emerald' : 'amber'}>{m.status}</StatusPill>
                  </div>
                  <span className="font-mono text-xs text-zinc-500">{m.component} · {m.windowStart} → {m.windowEnd}</span>
                </div>
                {m.status !== 'completed' && (
                  <button
                    type="button"
                    onClick={() => handleCompleteMaintenance(m.id)}
                    className="rounded-md border border-emerald-500/35 bg-emerald-500/12 px-2.5 py-1 text-xs font-medium text-emerald-300 hover:bg-emerald-500/20"
                  >
                    Mark completed
                  </button>
                )}
              </div>
              <p className="m-0 mt-2 text-xs text-zinc-300">{m.message}</p>
            </Panel>
          ))}
        </div>

        <div className="grid gap-3">
          <div className="flex items-center justify-between">
            <h3 className="m-0 text-xs font-semibold uppercase tracking-wider text-zinc-400">Incidents (Ops Console &amp; Better Stack)</h3>
            <span className="font-mono text-[11px] text-zinc-500">{incidents.length} total</span>
          </div>
          {incidents.map(inc => (
            <Panel key={inc.id} className="p-4">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="grid gap-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs text-zinc-400">{inc.id}</span>
                    <strong className="text-sm text-zinc-100">{inc.title}</strong>
                    <StatusPill tone={inc.source === 'betterstack' ? 'indigo' : 'default'}>
                      {inc.source === 'betterstack' ? 'Better Stack' : 'Ops console'}
                    </StatusPill>
                    <StatusPill tone={inc.severity === 'critical' ? 'rose' : inc.severity === 'major' ? 'amber' : 'indigo'}>
                      {inc.severity}
                    </StatusPill>
                    <StatusPill tone={inc.status === 'resolved' ? 'emerald' : 'rose'}>
                      {inc.status}
                    </StatusPill>
                  </div>
                  <span className="text-xs text-zinc-500">{inc.component} · Started {inc.startedAt}</span>
                </div>
                {inc.source === 'betterstack' ? (
                  <span className="font-mono text-[11px] text-zinc-500">Synced from Better Stack</span>
                ) : (
                  inc.status !== 'resolved' && (
                    <button
                      type="button"
                      onClick={() => handleResolveIncident(inc.id)}
                      className="rounded-md border border-emerald-500/35 bg-emerald-500/12 px-2.5 py-1 text-xs font-medium text-emerald-300 hover:bg-emerald-500/20"
                    >
                      Resolve incident
                    </button>
                  )
                )}
              </div>
              <div className="mt-3 grid gap-2 border-t border-zinc-800 pt-3">
                {inc.updates.map(u => (
                  <div key={u.id} className="flex items-start justify-between gap-3 text-xs">
                    <div>
                      <span className="font-mono uppercase text-zinc-400">{u.status}</span>
                      <span className="mx-1.5 text-zinc-600">·</span>
                      <span className="text-zinc-200">{u.message}</span>
                    </div>
                    <span className="shrink-0 font-mono text-[11px] text-zinc-500">{u.time}</span>
                  </div>
                ))}
                {inc.source === 'ops_console' && inc.status !== 'resolved' && (
                  <div className="mt-2 flex flex-wrap gap-2 border-t border-zinc-800/70 pt-2.5">
                    <select
                      value={incUpdateDrafts[inc.id]?.status ?? 'identified'}
                      onChange={e =>
                        setIncUpdateDrafts(prev => ({
                          ...prev,
                          [inc.id]: { status: e.target.value as IncidentStatus, message: prev[inc.id]?.message ?? '' },
                        }))
                      }
                      className="rounded-md border border-zinc-800 bg-[#09090b] px-2 py-1 text-[11px]"
                    >
                      <option value="investigating">Investigating</option>
                      <option value="identified">Identified</option>
                      <option value="monitoring">Monitoring</option>
                    </select>
                    <input
                      type="text"
                      value={incUpdateDrafts[inc.id]?.message ?? ''}
                      onChange={e =>
                        setIncUpdateDrafts(prev => ({
                          ...prev,
                          [inc.id]: { status: prev[inc.id]?.status ?? 'identified', message: e.target.value },
                        }))
                      }
                      placeholder="Post a progress update..."
                      className="min-w-45 flex-1 rounded-md border border-zinc-800 bg-[#09090b] px-2.5 py-1 text-[11.5px] text-zinc-100 placeholder:text-zinc-500"
                    />
                    <button
                      type="button"
                      onClick={() => handleAddIncidentUpdate(inc.id)}
                      className="rounded-md bg-indigo-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-indigo-500"
                    >
                      Post update
                    </button>
                  </div>
                )}
              </div>
            </Panel>
          ))}
        </div>
      </div>
    </div>
  );
}
