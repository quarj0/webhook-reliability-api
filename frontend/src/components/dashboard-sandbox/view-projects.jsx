import { DashboardNoProjects } from "../dashboard-reference-states";
import { DashboardProjectCard, DashboardProjectListHeader } from "../dashboard-project-cards";
import { Plus, Trash2 } from "lucide-react";

export function SandboxProjects({ projects, activeProjectId, setActiveProjectId, setShowCreateProjectModal, currentPlan, onDeleteProject }) {
  const create = () => setShowCreateProjectModal(true);
  return <div className="space-y-4">
    <DashboardProjectListHeader title={`Workspace Projects (${projects.length} / ${currentPlan.projectLimit})`}
      description="Each project has its own inbound sources, destinations and delivery history."
      action={<button type="button" onClick={create} className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-500">
        <Plus size={14} aria-hidden="true" /> New Project
      </button>} />
    {projects.length === 0 ? <DashboardNoProjects onCreate={create} /> : (
      <div className="hs-project-reference-grid">
        {projects.map(project => <DashboardProjectCard key={project.id} name={project.name}
          environment="Test Mode"
          active={project.id === activeProjectId}
          identifier={<p className="font-mono text-[11px] text-zinc-500">{project.id}</p>}
          action={<div className="flex items-center gap-2">
            {project.id === activeProjectId ? <span className="font-mono text-[11px] text-emerald-400">Active Context</span>
              : <button type="button" onClick={() => setActiveProjectId(project.id)}
                  className="text-xs text-indigo-400 hover:text-indigo-300">Switch to project →</button>}
            <button type="button" onClick={() => onDeleteProject(project)} aria-label={`Delete ${project.name}`}
              className="rounded-lg border border-zinc-800 bg-zinc-900 p-1.5 text-zinc-400 hover:border-rose-500/30 hover:bg-rose-500/15 hover:text-rose-300">
              <Trash2 size={14} aria-hidden="true" />
            </button>
          </div>}
          metadata={[
            <><span>Data Plane Provisioning</span>{project.engineProvisioned ? `Synced (${project.syncedAt})` : 'Pending'}</>,
            <><span>Period Usage & Resources</span>{project.eventsThisPeriod.toLocaleString()} ev • {project.destinationsCount} dest</>,
          ]}
        />)}
      </div>
    )}
  </div>;
}
