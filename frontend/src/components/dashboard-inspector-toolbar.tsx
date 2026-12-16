import type { ReactNode } from "react";

/** Shares toolbar layout without sharing the two environments' data queries. */
export function DashboardInspectorToolbar({ primary, secondary }: { primary: ReactNode; secondary: ReactNode }) {
  return <section className="hs-inspector-toolbar" aria-label="Delivery filters and export">
    <div className="hs-inspector-toolbar-primary">{primary}</div>
    <div className="hs-inspector-toolbar-secondary">{secondary}</div>
  </section>;
}
