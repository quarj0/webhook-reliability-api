import { DashboardNoProjects } from "../dashboard-reference-states";
import { Plus, Trash2 } from "lucide-react";

export function SandboxProjects({ projects, activeProjectId, setActiveProjectId, setShowCreateProjectModal, currentPlan, onDeleteProject }) {
  return (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-sm font-semibold text-zinc-100">
                    Workspace Projects ({projects.length} / {currentPlan.projectLimit})
                  </h2>
                  <p className="text-xs text-zinc-400 mt-0.5">
                    Each project is automatically provisioned in the delivery data plane with isolated policies and retention.
                  </p>
                </div>
                <button
                  onClick={() => setShowCreateProjectModal(true)}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                >
                  <Plus className="w-3.5 h-3.5" />
                  New Project
                </button>
              </div>

              {projects.length === 0 && <DashboardNoProjects onCreate={() => setShowCreateProjectModal(true)} />}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {projects.map((proj) => (
                  <div
                    key={proj.id}
                    className={`p-4 rounded-xl bg-[#111113] border space-y-3 ${
                      proj.id === activeProjectId ? 'border-indigo-500/40' : 'border-zinc-800/90'
                    }`}
                  >
                    <div className="flex items-start justify-between">
                      <div>
                        <div className="flex items-center gap-2">
                          <h3 className="text-sm font-semibold text-zinc-100">{proj.name}</h3>
                          <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-zinc-900 border border-zinc-800 text-zinc-400">
                            {proj.environment}
                          </span>
                        </div>
                        <p className="font-mono text-[11px] text-zinc-500 mt-0.5">{proj.id}</p>
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                      {proj.id !== activeProjectId ? (
                        <button
                          onClick={() => setActiveProjectId(proj.id)}
                          className="text-xs text-indigo-400 hover:text-indigo-300 cursor-pointer"
                        >
                          Switch to project →
                        </button>
                      ) : (
                        <span className="text-[11px] font-mono text-emerald-400">Active Context</span>
                      )}
                        <button type="button" onClick={() => onDeleteProject(proj)}
                          aria-label={`Delete ${proj.name}`}
                          className="rounded-lg border border-zinc-800 bg-zinc-900 p-1.5 text-zinc-400 hover:border-rose-500/30 hover:bg-rose-500/15 hover:text-rose-300">
                          <Trash2 size={14} aria-hidden="true" />
                        </button>
                      </div>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs">
                      <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                        <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                          Data Plane Provisioning
                        </span>
                        <span className="font-mono text-emerald-400 mt-0.5 block">
                          {proj.engineProvisioned ? `Synced (${proj.syncedAt})` : 'Pending'}
                        </span>
                      </div>
                      <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                        <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                          Period Usage & Resources
                        </span>
                        <span className="font-mono text-zinc-200 mt-0.5 block">
                          {proj.eventsThisPeriod.toLocaleString()} ev • {proj.destinationsCount} dest
                        </span>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          );
}
