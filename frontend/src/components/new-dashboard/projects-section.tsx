/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { Check, Copy, FolderKanban, Plus, Trash2 } from 'lucide-react';
import { PlanUpgradeNotice } from './plan-upgrade';

import { relativeEventTime } from './delivery-telemetry';

export function ProvisioningStatus({project}) {
  const stamp = project?.report?.synced_at;
  if (stamp === null) return <span className="text-zinc-400">Pending</span>;
  if (typeof stamp !== 'string' || !Number.isFinite(Date.parse(stamp)))
    return <span className="text-zinc-400">Unavailable</span>;
  const stale = project.observedAt - Date.parse(stamp) >= 300000;
  return <span title={stamp} className={stale ? 'text-amber-400' : 'text-emerald-400'}>
    {stale ? 'Last sync' : 'Synced'} ({relativeEventTime(stamp, project.observedAt)})
  </span>;
}

export function ProjectsSection({
  projects, live, currentPlan, canCreateLive, setShowCreateProjectModal,
  projectInventory, activeProjectId, setActiveProjectId, setProjectToDelete,
  setDeleteConfirmSlug, liveInventory, copyToClipboard, copiedId,
}) {
  const accountId = liveInventory.projects.find(p => p.id === activeProjectId)?.accountId;
  const membership = liveInventory.memberships.find(m => accountId && m.account_id === accountId)
    ?? (liveInventory.memberships.length === 1 ? liveInventory.memberships[0] : null);
  const slots = membership?.project_allowance;
  const showLimit = live && Number.isSafeInteger(slots?.active_project_limit)
    && slots.active_project_limit > 0 && projects.every(p => p.accountId === membership?.account_id);
  const metric = value => Number.isSafeInteger(value) && value >= 0 ? value.toLocaleString() : '—';
  const full = live
    ? !canCreateLive && membership?.can_create_project === false && ["owner","admin"].includes(membership?.role)
      && slots?.remaining_project_slots === 0 && Number.isSafeInteger(slots?.active_projects)
      && Number.isSafeInteger(slots?.active_project_limit) && slots.active_projects >= slots.active_project_limit
      && ((slots.plan === "free" && slots.active_project_limit === 1) || (slots.plan === "flex" && slots.active_project_limit === 3))
    : ["free","flex"].includes(currentPlan.id) && projects.length >= currentPlan.projectLimit;
  const capacityFeature = (live ? slots?.plan : currentPlan.id) === "flex" ? "team_project_capacity" : "project_capacity";
  return (
    <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-sm font-semibold text-zinc-100">
                    Workspace Projects ({projects.length}{live ? (showLimit ? ' / ' + slots.active_project_limit : '') : ' / ' + currentPlan.projectLimit})
                  </h2>
                  <p className="text-xs text-zinc-400 mt-0.5">
                    Manage projects with isolated policies, resources and retention.
                  </p>
                </div>
                <button
                  disabled={live && !canCreateLive || !live && full}
                  onClick={() => setShowCreateProjectModal(true)}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                >
                  <Plus className="w-3.5 h-3.5" />
                  New Project
                </button>
              </div>

              {full && <PlanUpgradeNotice feature={capacityFeature} included={false} />}

              {projects.length === 0 ? (
                <div className="rounded-xl bg-[#111113] border border-dashed border-zinc-800 p-10 text-center space-y-3">
                  <FolderKanban className="w-7 h-7 text-indigo-400 mx-auto" />
                  <h3 className="text-sm font-semibold text-zinc-100">
                    No projects created in this workspace
                  </h3>
                  <p className="text-xs text-zinc-400 max-w-md mx-auto">
                    Provision an application project to configure inbound webhook sources, outbound destinations, and scoped API keys.
                  </p>
                  <button
                    type="button"
                    disabled={live && !canCreateLive || !live && full}
                  onClick={() => setShowCreateProjectModal(true)}
                    className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    Create Your First Project
                  </button>
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {projectInventory.map((proj) => (
                    <div
                      key={proj.id}
                      className={`p-4 rounded-xl bg-[#111113] border space-y-3 ${
                        proj.id === activeProjectId ? 'border-indigo-500/40' : 'border-zinc-800/90'
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-2">
                            <h3 className="text-sm font-semibold text-zinc-100">{proj.name}</h3>
                            <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-zinc-900 border border-zinc-800 text-zinc-400">
                              {proj.environment}
                            </span>
                          </div>
                          <div className="mt-0.5 flex min-w-0 items-center gap-1.5">
                            <p className="min-w-0 truncate font-mono text-[11px] text-zinc-500" title={proj.id}>{proj.id}</p>
                            <button
                              type="button"
                              aria-label={`Copy project ID for ${proj.name}`}
                              title="Copy project ID"
                              className="inline-flex min-h-7 min-w-7 shrink-0 items-center justify-center rounded text-zinc-400 hover:text-zinc-200"
                              onClick={() => void copyToClipboard(proj.id, "project-id:" + proj.id)}
                            >
                              {copiedId === "project-id:" + proj.id ? <Check className="w-3.5 h-3.5 text-emerald-400" aria-hidden="true" /> : <Copy className="w-3.5 h-3.5" aria-hidden="true" />}
                            </button>
                          </div>
                          {live && <p className="text-xs text-zinc-400 mt-1">{proj.accountName} · {proj.role}</p>}
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          {proj.id !== activeProjectId ? (
                            <button
                              onClick={() => setActiveProjectId(proj.id)}
                              className="text-xs text-indigo-400 hover:text-indigo-300 cursor-pointer"
                            >
                              Switch →
                            </button>
                          ) : (
                            <span className="text-[11px] font-mono text-emerald-400">Active</span>
                          )}
                          <button
                            type="button"
                            onClick={() => {
                              setProjectToDelete(proj);
                              setDeleteConfirmSlug('');
                            }}
                            className="p-1.5 rounded-lg bg-zinc-900 hover:bg-rose-500/15 border border-zinc-800 hover:border-rose-500/30 text-zinc-400 hover:text-rose-300 transition-colors cursor-pointer"
                            disabled={live && (proj.role !== 'owner' || liveInventory.capabilities?.deletion !== true)}
                            title={`Delete ${proj.name}`}
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs">
                        <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                          <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                            Data Plane Provisioning
                          </span>
                          <span className="font-mono text-emerald-400 mt-0.5 block">
                            {live ? <ProvisioningStatus project={proj} /> : proj.engineProvisioned ? `Synced (${proj.syncedAt})` : 'Pending'}
                          </span>
                        </div>
                        <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                          <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                            Period Usage & Resources
                          </span>
                          <span className="font-mono text-zinc-200 mt-0.5 block">
                            {live ? <>{metric(proj.report?.events)} ev • {metric(proj.report?.destinations)} dest • {metric(proj.report?.sources)} sources • {metric(proj.report?.active_keys)} keys</> : <>{(proj.eventsThisPeriod || 0).toLocaleString()} ev • {proj.destinationsCount} dest • {proj.sourcesCount} sources • {proj.activeKeysCount} keys</>}
                          </span>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
  );
}
