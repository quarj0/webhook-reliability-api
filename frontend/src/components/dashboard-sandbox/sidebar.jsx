import { DashboardModeSwitch } from "../dashboard-frame";
import { DashboardRailHeader, DashboardRailGroup, DashboardRailRow, DashboardRailNoProject, dashboardRailLink } from "../dashboard-rail";
import { ThemeToggle } from "../theme-toggle";
import { X } from "lucide-react";

export function DashboardSidebar({
  currentPlan,
  workspaceName,
  projects,
  activeProjectId,
  onSelectProject,
  navSections,
  activeNav,
  onSelectNav,
  mobileOpen,
  onCloseMobile,
  liveHref,
}) {
  const activeProj = projects.find((p) => p.id === activeProjectId) || projects[0];
  const usagePct = Math.min(100, Math.round(((activeProj?.eventsThisPeriod ?? 0) / currentPlan.quotaLimit) * 100));

  const sidebarContent = (
    <aside className="hs-shared-rail w-64 h-full bg-[#0c0c0e] border-r border-zinc-800/90 flex flex-col justify-between overflow-hidden">
      <DashboardRailHeader
        mode={<DashboardModeSwitch mode="test" href={liveHref} onSwitch={onCloseMobile} />}
        workspace={<button type="button" onClick={() => { onSelectNav("workspace"); onCloseMobile(); }}>{workspaceName}</button>}
        settings={<ThemeToggle className="console-theme-toggle" />}
        close={<button type="button" onClick={onCloseMobile}
          className="lg:hidden p-1.5 rounded-lg text-zinc-400 hover:bg-zinc-900"
          aria-label="Close navigation menu"><X size={16} /></button>}
        project={projects.length > 0 ? (
          <select aria-label="Choose project" value={activeProj?.id ?? ""}
            onChange={(e) => onSelectProject(e.target.value)}>
            {projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}
          </select>
        ) : (
          <button type="button" onClick={() => { onSelectNav('projects'); onCloseMobile(); }}
            className="hs-rail-new-project"><DashboardRailNoProject /></button>
        )}
      />
      <nav aria-label="Workspace navigation" id="hs-test-navigation" className="hs-rail-navigation">
        {navSections.map((section) => (
          <DashboardRailGroup key={section.label} label={section.label}>
            {section.items.map((item) => {
              const Icon = item.icon;
              return <button key={item.id} type="button"
                className={dashboardRailLink}
                aria-current={activeNav === item.id ? "page" : undefined}
                onClick={() => { onSelectNav(item.id); onCloseMobile(); }}>
                <DashboardRailRow icon={<Icon />} label={item.label} badge={item.badge} />
              </button>;
            })}
          </DashboardRailGroup>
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
