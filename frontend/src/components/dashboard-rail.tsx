import type { ReactNode } from "react";
import { DashboardBrand } from "./dashboard-frame";

export const dashboardRailLink = "hs-rail-item hs-shared-nav-item";

export function DashboardRailHeader({ brand, mode, project, close, workspace, settings }: {
  brand?: ReactNode; mode: ReactNode; project: ReactNode; close?: ReactNode; workspace?: ReactNode; settings?: ReactNode;
}) {
  return <div className="hs-rail-header">
    <div className="hs-rail-brand">{brand ?? <DashboardBrand />}<span className="hs-rail-header-actions">{settings}{close}</span></div>
    {mode}
    <div className="hs-rail-project">
      <span className="hs-rail-label">Active Project</span>
      {project}
      {workspace && <div className="hs-rail-workspace">{workspace}</div>}
    </div>
  </div>;
}

export function DashboardRailGroup({ label, children }: { label: string; children: ReactNode }) {
  return <div role="group" aria-label={label} className="hs-rail-group">
    <span aria-hidden="true" className="hs-shared-nav-heading">{label}</span>
    {children}
  </div>;
}

export function DashboardRailRow({ icon, label, badge }: { icon: ReactNode; label: string; badge?: ReactNode }) {
  return <>
    <span aria-hidden="true" className="hs-rail-row-icon">{icon}</span>
    <span className="hs-rail-row-label">{label}</span>
    {badge != null && <span className={badge === "Unavailable" ? "hs-reference-nav-badge" : "hs-rail-count"}>{badge}</span>}
  </>;
}

export function DashboardRailNoProject({ suffix = "+ Create" }: { suffix?: string }) {
  return <><span>No projects yet</span><span className="font-mono text-[10px]">{suffix}</span></>;
}
