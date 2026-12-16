import type { ReactNode } from "react";

const colors = {
  test: {
    card: "border-zinc-800/90 bg-[#111113] text-zinc-100",
    metric: "border-zinc-800 bg-[#09090b] text-zinc-200",
  },
  live: {
    card: "border-zinc-200 bg-white text-zinc-900 [html[data-theme=dark]_&]:border-zinc-800/90 [html[data-theme=dark]_&]:bg-[#111113] [html[data-theme=dark]_&]:text-zinc-100",
    metric: "border-zinc-200 bg-zinc-50 text-zinc-900 [html[data-theme=dark]_&]:border-zinc-800 [html[data-theme=dark]_&]:bg-[#09090b] [html[data-theme=dark]_&]:text-zinc-200",
  },
};
type Mode = keyof typeof colors;
export const destinationRegisterClass = "inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50";

export function destinationCardActionClass(mode: Mode = "live") {
  const layout = "inline-flex min-h-8 items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium disabled:opacity-50 aria-disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-500 max-sm:min-h-11";
  return layout + (mode === "test" ? " border-zinc-700/80 bg-zinc-900 text-zinc-200 hover:bg-zinc-800" :
    " border-zinc-300 bg-zinc-50 text-zinc-800 hover:bg-zinc-100 [html[data-theme=dark]_&]:border-zinc-700/80 [html[data-theme=dark]_&]:bg-zinc-900 [html[data-theme=dark]_&]:text-zinc-200 [html[data-theme=dark]_&]:hover:bg-zinc-800");
}

export function DestinationInventoryHeader({ summary, action }: { summary: ReactNode; action?: ReactNode }) {
  return <header className="flex flex-wrap items-center justify-between gap-3">
    <p className="text-xs text-zinc-500 [html[data-theme=dark]_&]:text-zinc-400">{summary}</p>
    {action}
  </header>;
}

export function DestinationInventoryCards({ children }: { children: ReactNode }) {
  return <div className="grid min-w-0 grid-cols-1 gap-3">{children}</div>;
}

export function DestinationInventoryCard({ name, url, reference, status, actions, metrics, children, mode = "live", busy }: {
  name: string; url: string; reference?: string; status?: ReactNode; actions?: ReactNode;
  metrics?: ReactNode; children?: ReactNode; mode?: Mode; busy?: boolean;
}) {
  return <section aria-label={name + " destination"} aria-busy={busy}
    className={"destination-row min-w-0 space-y-3 rounded-xl border p-4 " + colors[mode].card}>
    <header className="flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0 max-w-full">
        <div className="flex flex-wrap items-center gap-2.5">
          <h3 className="break-all text-sm font-semibold">{name}</h3>
          {status}
        </div>
        <p className="mt-1 font-mono text-xs text-zinc-500 [overflow-wrap:anywhere] [html[data-theme=dark]_&]:text-zinc-400">{url}</p>
        {reference && <code className="block break-all text-xs text-zinc-500">{reference}</code>}
      </div>
      {actions}
    </header>
    {metrics && <dl className="grid grid-cols-2 gap-2.5 pt-1 text-xs sm:grid-cols-4">{metrics}</dl>}
    {children}
  </section>;
}

export function DestinationInventoryMetric({ label, children, controls, mode = "live" }: {
  label: string; children: ReactNode; controls?: ReactNode; mode?: Mode;
}) {
  return <div className={"flex min-w-0 items-center justify-between gap-2 rounded-lg border p-2.5 " + colors[mode].metric}>
    <div className="min-w-0">
      <dt className="block font-mono text-[10px] uppercase text-zinc-500">{label}</dt>
      <dd className="mt-0.5 block break-words font-mono text-xs">{children}</dd>
    </div>
    {controls && <div className="flex shrink-0 items-center gap-1">{controls}</div>}
  </div>;
}
