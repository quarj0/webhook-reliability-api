import type { ReactNode } from "react";

export function DashboardWorkspaceGrid({ profile, invitation }: { profile: ReactNode; invitation: ReactNode }) {
  return <div className="hs-reference-workspace-grid">{profile}{invitation}</div>;
}
