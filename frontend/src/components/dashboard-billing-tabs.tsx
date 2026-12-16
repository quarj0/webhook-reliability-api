const sections = [
  ["overview", "Overview"],
  ["plans", "Plans & credits"],
  ["history", "Payment history"],
] as const;

export type DashboardBillingTab = typeof sections[number][0];

export function DashboardBillingTabs({ active, onChange }: {
  active: DashboardBillingTab;
  onChange: (section: DashboardBillingTab) => void;
}) {
  return (
    <nav aria-label="Billing sections" className="workspace-actions flex flex-wrap gap-2">
      {sections.map(([id, label]) => (
        <button
          key={id}
          type="button"
          aria-pressed={active === id}
          className={
            "rounded-lg border px-3 py-2 text-xs font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-500 " +
            (active === id
              ? "border-transparent bg-indigo-600 text-white"
              : "border-[var(--console-border)] bg-[var(--console-panel)] text-[var(--console-text)] hover:bg-[var(--console-subtle)]")
          }
          onClick={() => onChange(id)}
        >
          {label}
        </button>
      ))}
    </nav>
  );
}
