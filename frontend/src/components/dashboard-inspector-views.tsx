export type DashboardInspectorView = "Deliveries" | "Attempts";

export function DashboardInspectorViews({ current, onChange }: {
  current: DashboardInspectorView;
  onChange: (view: DashboardInspectorView) => void;
}) {
  return <nav className="inspector-view-toggle" aria-label="Inspector views">
    {(["Deliveries", "Attempts"] as const).map(view => <button key={view} type="button"
      aria-pressed={view === current} onClick={() => onChange(view)}>{view}</button>)}
  </nav>;
}
