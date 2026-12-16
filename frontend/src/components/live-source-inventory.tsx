"use client";

import { useState } from "react";
import Link from "next/link";
import { Search } from "lucide-react";

import { InventoryUrlCopy } from "@/components/inventory-url-copy";
import { EntityDetailCard } from "@/components/dashboard-entity-detail";

const pageSize = 12;
type Source = { id: string; name: string; provider: string; routing: string; active: boolean; connections: number; url: string | null };
const pill = "workspace-button workspace-button-alt shrink-0 aria-pressed:border-indigo-500 aria-pressed:text-indigo-600 [html[data-theme=dark]_&]:aria-pressed:text-indigo-300";

function SourceCells({ source, base }: { source: Source; base: string }) {
  return <>
    <div className="min-w-0">
      <small className="block text-zinc-500">{source.provider}</small>
      <Link className="break-words font-semibold underline-offset-4 hover:underline" href={base + "/sources/" + source.id}>{source.name}</Link>
    </div>
    <div>{source.routing === "reference" ? "Reference mapping" : source.routing === "rules" ? "Event rules" : "Routing unavailable"}</div>
    <div>{source.connections} {source.connections === 1 ? "connection" : "connections"}</div>
    <div><span className="workspace-badge">{source.active ? "Active" : "Paused"}</span></div>
  </>;
}

export function LiveSourceInventory({ sources, base, canManage }: { sources: Source[]; base: string; canManage: boolean }) {
  const [query, setQuery] = useState("");
  const [provider, setProvider] = useState("");
  const [status, setStatus] = useState("all");
  const [sort, setSort] = useState("name");
  const [view, setView] = useState<"table" | "cards">("table");
  const [page, setPage] = useState(1);
  const providerCounts = new Map<string, number>();
  sources.forEach(source => providerCounts.set(source.provider, (providerCounts.get(source.provider) ?? 0) + 1));
  const match = query.trim().toLowerCase();
  const filtered = sources.filter(source =>
    (!provider || provider === source.provider) &&
    (status === "all" || source.active === (status === "active")) &&
    (!match || [source.name, source.id, source.provider, source.url ?? ""].some(value => value.toLowerCase().includes(match)))
  ).sort((left, right) => (sort === "connections" ? right.connections - left.connections : 0) || left.name.localeCompare(right.name));
  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize));
  const activePage = Math.min(page, pageCount);
  const visible = filtered.slice((activePage - 1) * pageSize, activePage * pageSize);

  return (
    <div className="space-y-4">
      <EntityDetailCard title={`Inbound Webhook Sources (${sources.length})`}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="workspace-muted">Dedicated ingestion URLs with provider signature verification.</p>
          {canManage ? <Link className="workspace-button" href={base + "/connections/new"}>New Source</Link> :
            <button className="workspace-button" type="button" disabled>New Source</button>}
        </div>
        <div role="group" aria-label="Filter by provider" className="flex flex-wrap gap-2">
          <button className={pill} type="button" aria-pressed={provider === ""} onClick={() => { setProvider(""); setPage(1); }}>All ({sources.length})</button>
          {[...providerCounts].sort(([left], [right]) => left.localeCompare(right)).map(([name, count]) =>
            <button className={pill} key={name} type="button" aria-pressed={provider === name} onClick={() => { setProvider(name); setPage(1); }}>{name} ({count})</button>)}
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <label className="workspace-field min-w-0 basis-full sm:flex-1">
            <span className="flex items-center gap-1"><Search size={14} aria-hidden="true" />Search sources</span>
            <input type="search" value={query} placeholder="Name, source ID, provider, or ingestion URL" onChange={event => { setQuery(event.target.value); setPage(1); }} />
          </label>
          <label className="workspace-field">Status
            <select aria-label="Source status" value={status} onChange={event => { setStatus(event.target.value); setPage(1); }}>
              <option value="all">All statuses</option><option value="active">Active</option><option value="paused">Paused</option>
            </select>
          </label>
          <label className="workspace-field">Sort
            <select aria-label="Sort sources" value={sort} onChange={event => { setSort(event.target.value); setPage(1); }}>
              <option value="name">Name (A → Z)</option><option value="connections">Connected routes</option><option value="volume" disabled>24h Volume (unavailable)</option>
            </select>
          </label>
          <div role="group" aria-label="Source view" className="flex flex-wrap gap-1">
            <button className={pill} type="button" aria-pressed={view === "table"} onClick={() => setView("table")}>Compact Table</button>
            <button className={pill} type="button" aria-pressed={view === "cards"} onClick={() => setView("cards")}>Cards</button>
          </div>
        </div>
      </EntityDetailCard>
      {visible.length === 0 ? <p role="status">No sources match these filters.</p> :
        <ul className={view === "cards" ? "grid gap-3 sm:grid-cols-2 xl:grid-cols-3" : "space-y-2"} aria-label="Incoming webhook sources">
          {visible.map(source => <li key={source.id} className={"workspace-card min-w-0 gap-3 text-xs " + (view === "cards" ? "grid grid-cols-1" : "grid grid-cols-2 lg:grid-cols-[1fr_1fr_1fr_auto]")}>
            <SourceCells source={source} base={base} />
            {source.url && <div className="col-span-full min-w-0"><InventoryUrlCopy url={source.url} /></div>}
          </li>)}
        </ul>}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p role="status">{filtered.length === 0 ? "0 sources" : `${(activePage - 1) * pageSize + 1}–${(activePage - 1) * pageSize + visible.length} of ${filtered.length} sources`}</p>
        {pageCount > 1 && <nav className="flex gap-2" aria-label="Source pages">
          <button className={pill} type="button" disabled={activePage === 1} onClick={() => setPage(activePage - 1)}>Previous</button>
          <span>Page {activePage} of {pageCount}</span>
          <button className={pill} type="button" disabled={activePage === pageCount} onClick={() => setPage(activePage + 1)}>Next</button>
        </nav>}
      </div>
    </div>
  );
}
