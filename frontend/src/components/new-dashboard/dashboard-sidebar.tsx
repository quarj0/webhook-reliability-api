"use client";

import { allowanceUsed, flexBalance, validUnits, type SidebarAllowance } from "@/lib/dashboard-allowance";

import { useSyncExternalStore, useState } from "react";
import { NavigationSearch } from "./navigation-search";
import { PanelLeftClose, PanelLeftOpen, LifeBuoy, X, type LucideIcon } from "lucide-react";
import { DashboardDate } from "../dashboard-date";

export interface NavItem {
  id: string;
  label: string;
  icon: LucideIcon;
  badge?: string | null;
}

export interface NavSection {
  label: string;
  items: NavItem[];
}

export interface SidebarProject {
  id: string;
  name: string;
}

export interface SidebarUserAccount {
  fullName: string;
  email: string;
}

export interface DashboardSidebarProps {
  prepareProduction?: () => void;
  workspaceDisplayName: string;
  currentPlan: { id: string; name: string };
  effectiveQuotaLimit: number | null;
  accountUsage: number | null;
  projects: SidebarProject[];
  activeProjectId: string;
  onSelectProject: (id: string) => void;
  activeEnvironment: string;
  onSelectEnvironment: (env: string) => void;
  navSections: NavSection[];
  activeNav: string;
  onSelectNav: (id: string) => void;
  mobileOpen: boolean;
  onCloseMobile: () => void;
  userAccount: SidebarUserAccount;
  live?: boolean;
  inventoryPhase?: "loading" | "ready" | "unavailable";
  allowance?: SidebarAllowance | null;
  allowancePhase?: "loading" | "ready" | "unavailable";
  allowanceStale?: boolean;
}

const subscribeLayout = () => () => {};
function compactPreference() {
  try { return localStorage.getItem("hookstride:compact-nav")==="1"; } catch { return false; }
}

export function DashboardSidebar({
  prepareProduction,
  workspaceDisplayName,
  currentPlan,
  effectiveQuotaLimit,
  accountUsage,
  projects,
  activeProjectId,
  onSelectProject,
  activeEnvironment,
  onSelectEnvironment,
  navSections,
  activeNav,
  onSelectNav,
  mobileOpen,
  onCloseMobile,
  live = false,
  inventoryPhase = "ready",
  allowance,
  allowancePhase,
  allowanceStale = false,
}: DashboardSidebarProps) {
  const workspaceInitials = workspaceDisplayName
    .split(/\s+/u)
    .slice(0, 2)
    .map((word) => Array.from(word)[0])
    .join("")
    .toUpperCase();
  const quotaCap = effectiveQuotaLimit;
  const isFlex = currentPlan.id === "flex";
  const used = live ? allowanceUsed(allowance) : accountUsage;
  const balance = live
    ? flexBalance(allowance)
    : quotaCap;
  const cap = live ? validUnits(allowance?.event_quota) ? allowance.event_quota : null : quotaCap;
  const usagePct = used !== null && cap !== null && cap > 0
    ? Math.min(100, Math.round(used / cap * 100)) : 0;

  const stored = useSyncExternalStore(subscribeLayout, compactPreference, () => false);
  const [override,setCompact] = useState<boolean|null>(null);
  const compact = override ?? stored;
  function toggle() {
    try { localStorage.setItem("hookstride:compact-nav",compact?"0":"1"); } catch {}
    setCompact(!compact);
  }
  function navigate(id:string) { onSelectNav(id); onCloseMobile(); }
  const search = <NavigationSearch sections={navSections} select={navigate} compact={compact && !mobileOpen}/>;
  const sidebarContent = (
    <aside className="w-64 h-full bg-[#0c0c0e] border-r border-zinc-800/90 flex flex-col justify-between overflow-hidden">
      <div className="p-4 border-b border-zinc-800/90 space-y-3 shrink-0">
        <div className="flex items-center justify-between">
          <div className="flex min-w-0 items-center gap-2.5">
            <div aria-hidden="true" className="w-7 h-7 shrink-0 overflow-hidden rounded-lg bg-indigo-600 flex items-center justify-center font-mono font-bold text-xs text-white">
              {workspaceInitials}
            </div>
            <span
              data-testid="sidebar-workspace-name"
              title={workspaceDisplayName}
              className="truncate font-semibold text-sm tracking-tight text-zinc-100"
            >
              {workspaceDisplayName}
            </span>
          </div>
          <button type="button" aria-label="Collapse sidebar" title="Collapse sidebar" onClick={toggle}
            className="hidden lg:block shrink-0 rounded p-1 text-zinc-400 hover:bg-zinc-800 hover:text-white">
            <PanelLeftClose size={16}/>
          </button>
          <button
            type="button"
            onClick={onCloseMobile}
            className="lg:hidden shrink-0 p-1.5 rounded-lg text-zinc-400 hover:text-zinc-200 hover:bg-zinc-900 cursor-pointer"
            aria-label="Close navigation menu"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {search}
        <div className="space-y-1">
          <span className="text-[10px] font-mono uppercase text-zinc-500 block">
            Environment
          </span>
          <div className="grid grid-cols-2 gap-1 p-1 rounded-lg bg-[#09090b] border border-zinc-800">
            {["Production", "Testing"].map((env) => {
              const selected = activeEnvironment === env;
              return (
                <button
                  key={env}
                  type="button"
                  onPointerEnter={env === "Production" && activeEnvironment === "Testing" ? prepareProduction : undefined}
                  onClick={() => onSelectEnvironment(env)}
                  className={`py-1.5 px-2 rounded-md text-[11px] font-mono transition-colors cursor-pointer flex items-center justify-center gap-1.5 ${
                    selected
                      ? env === "Production"
                        ? "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30"
                        : "bg-amber-500/15 text-amber-300 border border-amber-500/30"
                      : "text-zinc-500 hover:text-zinc-300"
                  }`}
                >
                  <span
                    className={`w-1.5 h-1.5 rounded-full ${
                      env === "Production" ? "bg-emerald-400" : "bg-amber-400"
                    }`}
                  />
                  {env}
                </button>
              );
            })}
          </div>
        </div>

        <div className="space-y-1">
          <label className="text-[10px] font-mono uppercase text-zinc-500 block">
            Active Project
          </label>
          {projects.length > 0 ? (
            <select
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
          ) : live && inventoryPhase === "loading" ? (
            <div aria-hidden="true" className="h-8 w-full rounded-lg border border-zinc-800 bg-zinc-900/50 animate-pulse" />
          ) : live && inventoryPhase === "unavailable" ? (
            <div className="w-full rounded-lg border border-zinc-800 px-2.5 py-2 text-xs text-zinc-500" role="status">
              Projects unavailable
            </div>
          ) : (
            <button
              type="button"
              onClick={() => {
                onSelectNav("projects");
                onCloseMobile();
              }}
              className="w-full bg-[#111113] hover:bg-zinc-900 border border-dashed border-zinc-700 rounded-lg px-2.5 py-1.5 text-xs text-indigo-300 text-left flex items-center justify-between cursor-pointer"
            >
              <span>No projects yet</span>
              <span className="font-mono text-[10px]">+ Create</span>
            </button>
          )}
        </div>
      </div>

      <nav className="flex-1 overflow-y-auto overscroll-contain p-3 space-y-5">
        {navSections.map((sec) => (
          <div key={sec.label} className="space-y-1">
            <div className="px-2.5 text-[10px] font-mono uppercase tracking-wider text-zinc-500">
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
                  className={`w-full flex items-center justify-between px-2.5 py-2 rounded-lg text-xs transition-colors cursor-pointer ${
                    isActive
                      ? "bg-indigo-600/15 text-indigo-200 border border-indigo-500/30 font-medium"
                      : "text-zinc-400 hover:text-zinc-100 hover:bg-zinc-900/70"
                  }`}
                >
                  <span className="flex items-center gap-2.5 truncate">
                    <Icon
                      className={`w-3.5 h-3.5 shrink-0 ${
                        isActive ? "text-indigo-400" : "text-zinc-500"
                      }`}
                    />
                    <span className="truncate">{item.label}</span>
                  </span>
                  {item.badge != null && (
                    <span className="px-1.5 py-0.2 rounded bg-zinc-900 border border-zinc-800 font-mono text-[10px] text-zinc-400">
                      {item.badge}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        ))}
      </nav>

      <div className="p-3.5 border-t border-zinc-800/90 bg-[#09090b] space-y-3 shrink-0">
        <button
          type="button"
          onClick={() => {
            onSelectNav("support");
            onCloseMobile();
          }}
          aria-current={activeNav === "support" ? "page" : undefined}
          className={`w-full p-2 rounded-lg bg-[#111113] hover:bg-zinc-900 border flex items-center gap-2.5 text-left transition-colors cursor-pointer ${
            activeNav === "support" ? "border-indigo-500/40" : "border-zinc-800/90"
          }`}
        >
          <div className="w-7 h-7 rounded-full bg-indigo-600/25 border border-indigo-500/40 flex items-center justify-center text-indigo-200 shrink-0">
            <LifeBuoy className="w-3.5 h-3.5" aria-hidden="true" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="text-xs font-medium text-zinc-100 truncate">Support</div>
            <div className="text-[10px] text-zinc-500 truncate">Here while you debug</div>
          </div>
        </button>

        {currentPlan.id === "testing" ? (
          <p className="text-[11px] text-zinc-400">Testing does not use Production allowance.</p>
        ) : live && !allowance ? (
          allowancePhase === "loading" ? (
            <div className="space-y-2" role="status" aria-label="Loading usage allowance">
              <div className="h-3 w-32 rounded bg-zinc-800/80 animate-pulse" />
              <div className="h-1.5 w-full rounded bg-zinc-800/80 animate-pulse" />
              <div className="h-2.5 w-24 rounded bg-zinc-800/80 animate-pulse" />
            </div>
          ) : (
            <p className="text-[11px] text-zinc-500" role="status">Usage data unavailable</p>
          )
        ) : (
          <div className="space-y-1.5">
            <div className="flex items-center justify-between text-[11px]">
              <span className="font-medium text-zinc-300">
                {isFlex ? "Flex credits remaining" : (currentPlan.id === "unknown" ? "Event" : currentPlan.name) + " Allowance"}
              </span>
              <span className="font-mono text-zinc-400">
                {isFlex ? balance?.toLocaleString() ?? "—" : used === null || cap === null ? "—" : usagePct + "%"}
              </span>
            </div>
            {!isFlex && <>
              <div className="w-full h-1.5 rounded-full bg-zinc-800 overflow-hidden" aria-hidden="true">
                <div className="h-full bg-indigo-500 rounded-full" style={{width: usagePct + "%"}} />
              </div>
              <div className="flex items-center justify-between text-[10px] font-mono text-zinc-400">
                <span data-testid="account-usage">{used === null ? "Usage unavailable" : used.toLocaleString() + " used"}</span>
                {cap !== null && <span>{cap.toLocaleString()}</span>}
              </div>
            </>}
            {live && allowanceStale && <p className="text-[10px] text-zinc-400" role="status">
              Usage updating{typeof allowance?.workspace_go_usage_observed_at === "string"
                ? <> · Last checked: <DashboardDate value={allowance.workspace_go_usage_observed_at}/></>
                : " · Latest usage not confirmed"}
            </p>}
          </div>
        )}
      </div>
    </aside>
  );

  return (
    <>
      <div className="hidden lg:block lg:h-screen lg:sticky lg:top-0 shrink-0">
        {compact ? <aside className="flex h-full w-14 flex-col items-center gap-2 border-r border-zinc-800 bg-[#0c0c0e] p-2">
          <button type="button" title="Expand sidebar" aria-label="Expand sidebar" onClick={toggle}
            className="rounded-lg p-2 text-zinc-400 hover:bg-zinc-900 hover:text-white"><PanelLeftOpen size={17}/></button>
          {search}
          <nav className="min-h-0 w-full overflow-y-auto [scrollbar-width:none]">
            {navSections.map(section => <div key={section.label} className="border-t border-zinc-800 py-1">
              {section.items.map(({id,label,icon:Icon}) => <button key={id} type="button"
                aria-label={label} title={label} aria-current={id===activeNav?"page":undefined} onClick={()=>navigate(id)}
                className="flex h-10 w-full items-center justify-center rounded-lg text-zinc-400 hover:bg-zinc-900 hover:text-white aria-[current=page]:bg-indigo-500/20 aria-[current=page]:text-indigo-300">
                <Icon size={16}/>
              </button>)}
            </div>)}
          </nav>
        </aside> : sidebarContent}
      </div>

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
