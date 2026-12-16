import Link from "next/link";
import type { ReactNode } from "react";

const tabs = ["General", "Delivery", "Health"] as const;
export type DestinationSection = typeof tabs[number];
const tabStyle = "inline-flex cursor-pointer items-center rounded-t-md border-b-2 border-transparent px-3 py-2 text-xs font-medium text-zinc-500 hover:text-indigo-600 aria-[current=page]:border-indigo-500 aria-[current=page]:text-indigo-700 aria-pressed:border-indigo-500 aria-pressed:text-indigo-400";

type DestinationSectionsProps = { active: DestinationSection } & (
  { href: string; select?: never } | { href?: never; select: (tab: DestinationSection) => void }
);

export function DestinationSections({ active, href, select }: DestinationSectionsProps) {
  return (
    <nav className="flex flex-wrap gap-1 border-b border-zinc-200 [html[data-theme=dark]_&]:border-zinc-800" aria-label="Destination sections">
      {tabs.map(tab => href !== undefined ?
        <Link key={tab} href={href + (tab === "General" ? "" : "/" + tab.toLowerCase())}
          aria-current={tab === active ? "page" : undefined} className={tabStyle + " [html[data-theme=dark]_&]:aria-[current=page]:text-indigo-400"}>
          {tab}
        </Link> :
        <button key={tab} type="button" aria-pressed={tab === active} className={tabStyle} onClick={() => select?.(tab)}>{tab}</button>
      )}
    </nav>
  );
}

export function EntityDetailCard({ title, children, mode = "live" }: { title: string; children: ReactNode; mode?: "test" | "live" }) {
  const color = mode === "test" ? "border-zinc-800/90 bg-[#111113] text-zinc-100" :
    "border-zinc-200 bg-white text-zinc-900 [html[data-theme=dark]_&]:border-zinc-800/90 [html[data-theme=dark]_&]:bg-[#111113] [html[data-theme=dark]_&]:text-zinc-100";
  return (
    <section aria-label={title} className={"min-w-0 space-y-3 rounded-xl border p-4 text-xs sm:p-5 " + color}>
      <h2 className="text-sm font-semibold">{title}</h2>
      {children}
    </section>
  );
}

export function LiveDestinationHeader({ projectId, destinationId, title, active, children }: {
  projectId: string; destinationId: string; title: string; active: DestinationSection; children?: ReactNode;
}) {
  const list = "/dashboard/projects/" + projectId + "/destinations";
  return (
    <header className="space-y-3">
      <Link className="workspace-back" href={list}>← Destinations</Link>
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="break-words text-base font-semibold">{title}</h1>
        <span className="workspace-badge">Live Mode</span>
      </div>
      {children}
      <DestinationSections active={active} href={list + "/" + destinationId} />
    </header>
  );
}
