import { DashboardBrand, DashboardModeSwitch } from "../dashboard-frame";
import { X } from "lucide-react";

export function DashboardSidebar({
  currentPlan,
  projects,
  activeProjectId,
  onSelectProject,
  navSections,
  activeNav,
  onSelectNav,
  mobileOpen,
  onCloseMobile,
}) {
  const activeProj = projects.find((p) => p.id === activeProjectId) || projects[0];
  const usagePct = Math.min(100, Math.round(((activeProj?.eventsThisPeriod ?? 0) / currentPlan.quotaLimit) * 100));

  const sidebarContent = (
    <aside className="hs-shared-rail w-64 h-full bg-[#0c0c0e] border-r border-zinc-800/90 flex flex-col justify-between overflow-hidden">
      <div className="p-4 border-b border-zinc-800/90 space-y-3 shrink-0">
        <div className="flex items-center justify-between">
          <DashboardBrand />
          <button
            type="button"
            onClick={onCloseMobile}
            className="lg:hidden p-1.5 rounded-lg text-zinc-400 hover:text-zinc-200 hover:bg-zinc-900 cursor-pointer"
            aria-label="Close navigation menu"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <DashboardModeSwitch mode="test" />

        {/* Active Project Selector */}
        <div className="space-y-1">
          <label className="text-[10px] font-mono uppercase text-zinc-500 block">
            Active Project
          </label>
          {projects.length > 0 ? (
          <select
            aria-label="Choose project"
            value={activeProjectId}
            onChange={(e) => onSelectProject(e.target.value)}
            className="w-full bg-[#111113] border border-zinc-800 rounded-lg px-2.5 py-1.5 text-xs text-zinc-100 focus:outline-none focus:border-indigo-500/60 cursor-pointer"
          >
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
          ) : (
            <button type="button" onClick={() => { onSelectNav('projects'); onCloseMobile(); }}
              className="flex w-full justify-between rounded-lg border border-dashed border-zinc-700 bg-[#111113] px-2.5 py-1.5 text-left text-xs text-indigo-300">
              <span>No projects yet</span><span className="font-mono text-[10px]">+ Create</span>
            </button>
          )}
        </div>
      </div>

      {/* Independently Scrollable Navigation List */}
      <nav aria-label="Workspace navigation" className="flex-1 overflow-y-auto overscroll-contain p-3 space-y-5">
        {navSections.map((sec) => (
          <div key={sec.label} className="space-y-1">
            <div className="hs-shared-nav-heading">
              {sec.label}
            </div>
            {sec.items.map((item) => {
              const Icon = item.icon;
              const isActive = activeNav === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => {
                    onSelectNav(item.id);
                    onCloseMobile();
                  }}
                  aria-current={isActive ? "page" : undefined}
                  className="hs-shared-nav-item w-full text-left"
                >
                  <span className="flex items-center gap-2.5 truncate">
                    <Icon className={`w-3.5 h-3.5 shrink-0 ${isActive ? 'text-indigo-400' : 'text-zinc-500'}`} />
                    <span className="truncate">{item.label}</span>
                  </span>
                  {item.badge != null && (
                    <span className={item.badge === "Unavailable" ? "hs-reference-nav-badge" : "px-1.5 rounded bg-zinc-900 border border-zinc-800 font-mono text-[10px] text-zinc-400"}>
                      {item.badge}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        ))}
      </nav>

      {/* Workspace Quota Footer */}
      <div className="p-4 border-t border-zinc-800/90 bg-[#09090b] space-y-2 shrink-0">
        <div className="flex items-center justify-between text-[11px]">
          <span className="font-medium text-zinc-300">{currentPlan.name} Allowance</span>
          <span className="font-mono text-zinc-400">{usagePct}%</span>
        </div>
        <div className="w-full h-1.5 rounded-full bg-zinc-800 overflow-hidden">
          <div className="h-full bg-indigo-500 rounded-full" style={{ width: `${usagePct}%` }} />
        </div>
        <div className="flex items-center justify-between text-[10px] font-mono text-zinc-500">
          <span>{(activeProj?.eventsThisPeriod ?? 0).toLocaleString()} used</span>
          <span>{currentPlan.quotaLimit.toLocaleString()}</span>
        </div>
      </div>
    </aside>
  );

  return (
    <>
      {/* Desktop Static Sidebar */}
      <div className="hidden lg:block lg:h-screen lg:sticky lg:top-0 shrink-0">
        {sidebarContent}
      </div>

      {/* Mobile Slide-Over Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 lg:hidden flex">
          <div
            className="fixed inset-0 bg-black/75 backdrop-blur-xs"
            onClick={onCloseMobile}
          />
          <div className="relative z-10 h-full">{sidebarContent}</div>
        </div>
      )}
    </>
  );
}
