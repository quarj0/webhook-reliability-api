import { useState } from "react";
import { Search, Copy, Check, Plus } from "lucide-react";
import { StatusPill, HighlightText } from "./primitives";

export function SandboxSources({ sources, setSources, connections, sourceQuery, setSourceQuery, sourceProviderFilter, setSourceProviderFilter, sourceStatusFilter, setSourceStatusFilter, sourceSortBy, setSourceSortBy, sourceViewMode, setSourceViewMode, sourcePage, setSourcePage, setShowAddSourceModal, SOURCES_PER_PAGE, copiedId, copyToClipboard, filteredSources, totalSourcePages, paginatedSources, sourceProviderCounts, handlePopulateScaleSources, events = [], onSelectEvent, onOpenRouting }) {
  const [selectedId, setSelectedId] = useState(null);
  const source = sources.find(item => item.id === selectedId);
  if (source) return <SandboxSourceDetail key={source.id} source={source} sources={sources} setSources={setSources}
    routes={connections.filter(route => resolveRouteSource(route, sources)?.id === source.id)}
    events={events.filter(event => event.sourceId === source.id)}
    copyToClipboard={copyToClipboard} copiedId={copiedId}
    onSelectEvent={onSelectEvent} onOpenRouting={onOpenRouting} onBack={() => setSelectedId(null)} />;
  return (
            <div className="space-y-4">
              <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h2 className="text-sm font-semibold text-zinc-100">
                      Inbound Webhook Sources ({sources.length})
                    </h2>
                    <p className="text-xs text-zinc-400 mt-0.5">
                      Dedicated ingestion URLs with raw payload signature verification and deduplication
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={handlePopulateScaleSources}
                      className="px-3 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-xs font-mono text-zinc-300 cursor-pointer"
                    >
                      {sources.length > 50 ? 'Reset to 4 Sources' : 'Simulate 108 Sources'}
                    </button>
                    <button
                      type="button"
                      onClick={() => setShowAddSourceModal(true)}
                      className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                    >
                      <Plus className="w-3.5 h-3.5" />
                      New Source
                    </button>
                  </div>
                </div>

                {/* Provider Filter Pills */}
                <div className="flex items-center gap-1.5 overflow-x-auto pb-1">
                  {Object.entries(sourceProviderCounts).map(([prov, count]) => (
                    <button
                      key={prov}
                      type="button"
                      onClick={() => {
                        setSourceProviderFilter(prov);
                        setSourcePage(1);
                      }}
                      className={`px-2.5 py-1 rounded-lg text-xs font-mono shrink-0 border transition-colors cursor-pointer ${
                        sourceProviderFilter === prov
                          ? 'bg-indigo-600/20 text-indigo-200 border-indigo-500/40'
                          : 'bg-[#09090b] text-zinc-400 border-zinc-800 hover:text-zinc-200'
                      }`}
                    >
                      {prov} ({count})
                    </button>
                  ))}
                </div>

                {/* Search, Status, Sort & Compact Table/Grid Switcher */}
                <div className="flex flex-col md:flex-row gap-2.5">
                  <div className="relative flex-1">
                    <Search className="w-4 h-4 text-zinc-500 absolute left-3 top-2.5" />
                    <input
                      type="text"
                      value={sourceQuery}
                      onChange={(e) => {
                        setSourceQuery(e.target.value);
                        setSourcePage(1);
                      }}
                      placeholder="Filter 100+ sources by name, source ID (src_...), provider, or ingestion URL..."
                      className="w-full bg-[#09090b] border border-zinc-800 rounded-lg pl-9 pr-16 py-2 text-xs text-zinc-100 placeholder:text-zinc-500 focus:outline-none focus:border-indigo-500/70 font-mono"
                    />
                    {sourceQuery && (
                      <button
                        onClick={() => {
                          setSourceQuery('');
                          setSourcePage(1);
                        }}
                        className="absolute right-2.5 top-2 text-[11px] font-mono text-zinc-400 hover:text-zinc-200 px-1.5 py-0.5 rounded bg-zinc-900 cursor-pointer"
                      >
                        Clear
                      </button>
                    )}
                  </div>

                  <select
                    value={sourceStatusFilter}
                    onChange={(e) => {
                      setSourceStatusFilter(e.target.value);
                      setSourcePage(1);
                    }}
                    className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-2 text-xs text-zinc-300 cursor-pointer"
                  >
                    <option value="All">Status: All</option>
                    <option value="Active">Active</option>
                    <option value="Paused">Paused</option>
                  </select>

                  <select
                    value={sourceSortBy}
                    onChange={(e) => setSourceSortBy(e.target.value)}
                    className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-2 text-xs text-zinc-300 cursor-pointer"
                  >
                    <option value="volume">Sort: 24h Volume (High → Low)</option>
                    <option value="routes">Sort: Connected Routes</option>
                    <option value="name">Sort: Name (A → Z)</option>
                  </select>

                  <div className="flex items-center bg-[#09090b] p-1 rounded-lg border border-zinc-800 shrink-0">
                    <button
                      onClick={() => setSourceViewMode('table')}
                      className={`px-2.5 py-1 rounded text-xs font-mono cursor-pointer ${
                        sourceViewMode === 'table'
                          ? 'bg-zinc-800 text-zinc-100'
                          : 'text-zinc-500 hover:text-zinc-300'
                      }`}
                    >
                      Compact Table
                    </button>
                    <button
                      onClick={() => setSourceViewMode('grid')}
                      className={`px-2.5 py-1 rounded text-xs font-mono cursor-pointer ${
                        sourceViewMode === 'grid'
                          ? 'bg-zinc-800 text-zinc-100'
                          : 'text-zinc-500 hover:text-zinc-300'
                      }`}
                    >
                      Cards
                    </button>
                  </div>
                </div>
              </div>

              {/* Compact High-Density Table View (Recommended for 100+ Sources) */}
              {sourceViewMode === 'table' ? (
                <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
                  <div className="overflow-x-auto">
                    <table className="w-full text-left border-collapse">
                      <thead>
                        <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500 bg-[#0c0c0e]">
                          <th className="py-2.5 px-4">Source & Provider</th>
                          <th className="py-2.5 px-4">Dedicated Ingestion URL</th>
                          <th className="py-2.5 px-4">Signature Auth</th>
                          <th className="py-2.5 px-4">24h Volume</th>
                          <th className="py-2.5 px-4">Status</th>
                          <th className="py-2.5 px-4 text-right">Actions</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-zinc-800/70 text-xs">
                        {paginatedSources.map((src) => (
                          <tr key={src.id} className="hover:bg-zinc-900/50">
                            <td className="py-2.5 px-4">
                              <div className="flex items-center gap-2">
                                <button type="button" aria-label={`View source details for ${src.name}`} onClick={() => setSelectedId(src.id)}
                                  className="text-left font-medium text-zinc-100 hover:text-indigo-300 hover:underline">
                                  <HighlightText text={src.name} query={sourceQuery} />
                                </button>
                                <span className="px-1.5 py-0.2 rounded bg-zinc-900 border border-zinc-800 font-mono text-[10px] text-indigo-300">
                                  {src.provider}
                                </span>
                              </div>
                              <div className="font-mono text-[10px] text-zinc-500 mt-0.5">
                                <HighlightText text={src.id} query={sourceQuery} /> •{' '}
                                {src.connectedDestinations} routes
                              </div>
                            </td>
                            <td className="py-2.5 px-4 font-mono text-[11px] text-zinc-300 max-w-[260px]">
                              <div className="flex items-center gap-2">
                                <span className="truncate">
                                  <HighlightText text={src.ingestUrl} query={sourceQuery} />
                                </span>
                                <button
                                  onClick={() => copyToClipboard(src.ingestUrl, src.id)}
                                  className="text-zinc-400 hover:text-zinc-200 shrink-0 cursor-pointer"
                                  title="Copy Ingestion URL"
                                >
                                  {copiedId === src.id ? (
                                    <Check className="w-3.5 h-3.5 text-emerald-400" />
                                  ) : (
                                    <Copy className="w-3.5 h-3.5" />
                                  )}
                                </button>
                              </div>
                            </td>
                            <td className="py-2.5 px-4 text-[11px] text-zinc-400">
                              {src.verification}
                            </td>
                            <td className="py-2.5 px-4 font-mono text-zinc-200">
                              {src.accepted24h.toLocaleString()}
                            </td>
                            <td className="py-2.5 px-4">
                              <StatusPill status={src.status} />
                            </td>
                            <td className="py-2.5 px-4 text-right">
                              <button
                                onClick={() => {
                                  setSources((prev) =>
                                    prev.map((item) =>
                                      item.id === src.id
                                        ? {
                                            ...item,
                                            status: item.status === 'Active' ? 'Paused' : 'Active',
                                          }
                                        : item
                                    )
                                  );
                                }}
                                className="px-2.5 py-1 rounded bg-zinc-900 hover:bg-zinc-800 border border-zinc-800 text-[11px] text-zinc-200 cursor-pointer"
                              >
                                {src.status === 'Active' ? 'Pause' : 'Resume'}
                              </button>
                            </td>
                          </tr>
                        ))}
                        {paginatedSources.length === 0 && (
                          <tr>
                            <td colSpan={6} className="py-10 text-center text-zinc-500">
                              No inbound sources match your filter criteria.
                            </td>
                          </tr>
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {paginatedSources.map((src) => (
                    <div
                      key={src.id}
                      className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <div className="flex items-center gap-2">
                            <button type="button" aria-label={`View source details for ${src.name}`} onClick={() => setSelectedId(src.id)}
                              className="text-left text-sm font-semibold text-zinc-100 hover:text-indigo-300 hover:underline">
                              <HighlightText text={src.name} query={sourceQuery} />
                            </button>
                            <span className="px-2 py-0.5 rounded bg-zinc-900 border border-zinc-800 text-[11px] font-mono text-indigo-300">
                              {src.provider}
                            </span>
                          </div>
                          <p className="text-[11px] text-zinc-400 mt-1">{src.verification}</p>
                        </div>
                        <StatusPill status={src.status} />
                      </div>

                      <div className="flex items-center justify-between gap-2 p-2.5 rounded-lg bg-[#09090b] border border-zinc-800 font-mono text-[11px] text-zinc-300">
                        <span className="truncate">{src.ingestUrl}</span>
                        <button
                          onClick={() => copyToClipboard(src.ingestUrl, src.id)}
                          className="text-zinc-400 hover:text-zinc-200 shrink-0 cursor-pointer"
                        >
                          {copiedId === src.id ? (
                            <Check className="w-3.5 h-3.5 text-emerald-400" />
                          ) : (
                            <Copy className="w-3.5 h-3.5" />
                          )}
                        </button>
                      </div>

                      <div className="flex items-center justify-between text-[11px] font-mono text-zinc-500">
                        <span>24h Accepted: {src.accepted24h.toLocaleString()}</span>
                        <span>Routes: {src.connectedDestinations} destinations</span>
                        <span className="text-emerald-400">Dedup: ON</span>
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {/* Pagination Footer for 100+ Sources */}
              <div className="px-4 py-3 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-wrap items-center justify-between gap-3 text-xs text-zinc-400">
                <span>
                  Showing{' '}
                  <strong className="font-mono text-zinc-100">
                    {filteredSources.length === 0 ? 0 : (sourcePage - 1) * SOURCES_PER_PAGE + 1}–
                    {Math.min(sourcePage * SOURCES_PER_PAGE, filteredSources.length)}
                  </strong>{' '}
                  of <strong className="font-mono text-zinc-100">{filteredSources.length}</strong>{' '}
                  matching sources
                </span>

                <div className="flex items-center gap-1.5 font-mono">
                  <button
                    onClick={() => setSourcePage((p) => Math.max(1, p - 1))}
                    disabled={sourcePage <= 1}
                    className="px-2.5 py-1 rounded bg-zinc-900 hover:bg-zinc-800 disabled:opacity-40 border border-zinc-800 text-zinc-200 cursor-pointer"
                  >
                    Prev
                  </button>
                  <span className="px-2.5 py-1 text-zinc-300">
                    Page {Math.min(sourcePage, totalSourcePages)} / {totalSourcePages}
                  </span>
                  <button
                    onClick={() => setSourcePage((p) => Math.min(totalSourcePages, p + 1))}
                    disabled={sourcePage >= totalSourcePages}
                    className="px-2.5 py-1 rounded bg-zinc-900 hover:bg-zinc-800 disabled:opacity-40 border border-zinc-800 text-zinc-200 cursor-pointer"
                  >
                    Next
                  </button>
                </div>
              </div>

              <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
                <div className="p-4 border-b border-zinc-800/90">
                  <h3 className="text-sm font-semibold text-zinc-100">Active Source-to-Destination Connections</h3>
                  <p className="text-xs text-zinc-400 mt-0.5">
                    Event filtering and frozen delivery contract modes per connected destination
                  </p>
                </div>
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500 bg-[#0c0c0e]">
                      <th className="py-2.5 px-4">Source</th>
                      <th className="py-2.5 px-4">Destination</th>
                      <th className="py-2.5 px-4">Event Filter</th>
                      <th className="py-2.5 px-4">Contract Mode</th>
                      <th className="py-2.5 px-4 text-right">Forwarded (24h)</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-800/70 text-xs">
                    {connections.map((c) => (
                      <tr key={c.id} className="hover:bg-zinc-900/50">
                        <td className="py-3 px-4 font-medium text-zinc-200">{resolveRouteSource(c, sources)?.name ?? c.sourceName}</td>
                        <td className="py-3 px-4 text-zinc-300">{c.destinationName}</td>
                        <td className="py-3 px-4 font-mono text-[11px] text-indigo-300">{c.eventFilter}</td>
                        <td className="py-3 px-4 font-mono text-[11px] text-zinc-400">{c.contractMode}</td>
                        <td className="py-3 px-4 text-right font-mono text-zinc-200">
                          {c.forwarded24h.toLocaleString()}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          );
}

const sourceCard = "space-y-3 rounded-xl border border-zinc-800/90 bg-[#111113] p-4 text-xs";
const sourceButton = "inline-flex items-center gap-1.5 rounded-lg border border-zinc-700/80 bg-zinc-900 px-2.5 py-1.5 text-xs text-zinc-200 hover:bg-zinc-800 disabled:opacity-50";

function resolveRouteSource(route, sources) {
  if (route.sourceId != null) return sources.find(source => source.id === route.sourceId);
  if (!route.sourceName) return undefined;
  // Prefer the saved identity for a legacy route if a new mock source reuses its name.
  return sources.find(source => source.routeSourceName === route.sourceName) ??
    sources.find(source => source.name === route.sourceName);
}

function SandboxSourceDetail({ source, sources, setSources, routes, events, copyToClipboard, copiedId, onSelectEvent, onOpenRouting, onBack }) {
  const [name, setName] = useState(source.name);
  const [message, setMessage] = useState("");
  const [hasError, setHasError] = useState(false);
  const copyId = "source-detail-" + source.id;
  const cleanName = name.trim();

  function save(event) {
    event.preventDefault();
    if (!cleanName || cleanName === source.name) return;
    if (sources.some(item => item.id !== source.id && [
      item.name, item.routeSourceName,
    ].some(value => value?.toLowerCase() === cleanName.toLowerCase()))) {
      setHasError(true);
      setMessage("Another test source already uses that name.");
      return;
    }
    setSources(previous => previous.map(item => item.id === source.id
      ? { ...item, routeSourceName: item.routeSourceName ?? item.name, name: cleanName }
      : item));
    setHasError(false);
    setMessage("Test source updated. No request was sent.");
  }

  return <section className="space-y-4" aria-label="Test source details">
    <button type="button" className={sourceButton} onClick={onBack}>← Sources</button>
    <header className="flex flex-wrap items-center gap-2">
      <h2 className="break-words text-base font-semibold text-zinc-100">{source.name}</h2>
      <StatusPill status={source.status} />
      <span className="text-xs text-amber-300">Test Mode</span>
    </header>
    <section className={sourceCard} aria-label="General settings">
      <h3 className="text-sm font-semibold">General settings</h3>
      <p className="text-zinc-400">{source.provider} · {source.verification}</p>
      <form className="space-y-2" onSubmit={save}>
        <label className="block space-y-1 text-zinc-300">Source name
          <input className="block w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-zinc-100"
            value={name} onChange={event => setName(event.target.value)} maxLength={120} required />
        </label>
        <button type="submit" disabled={!cleanName || cleanName === source.name} className={sourceButton}>Save changes</button>
      </form>
      <button type="button" className={sourceButton} onClick={() => setSources(previous => previous.map(item => item.id === source.id
        ? { ...item, status: item.status === "Active" ? "Paused" : "Active" } : item))}>
        {source.status === "Active" ? "Pause" : "Resume"}
      </button>
      {message && <p role={hasError ? "alert" : "status"}>{message}</p>}
    </section>
    <section className={sourceCard} aria-label="Incoming webhook URL">
      <h3 className="text-sm font-semibold">Incoming webhook URL</h3>
      <p className="text-zinc-400">This simulated address cannot accept real webhook traffic.</p>
      <div className="flex flex-wrap items-center gap-2">
        <code className="break-all text-zinc-300">{source.ingestUrl}</code>
        <button type="button" className={sourceButton} aria-label="Copy ingestion URL" onClick={() => copyToClipboard(source.ingestUrl, copyId)}>
          {copiedId === copyId ? <Check size={13} aria-hidden /> : <Copy size={13} aria-hidden />}
          {copiedId === copyId ? "Copied" : "Copy URL"}
        </button>
      </div>
    </section>
    <section className={sourceCard} aria-label="Routing summary">
      <h3 className="text-sm font-semibold">Routing summary</h3>
      {routes.length ? (
        <ul className="space-y-2">
          {routes.map(route => <li key={route.id} className="rounded-lg border border-zinc-800 bg-[#09090b] p-2">
            <strong>{route.destinationName ?? "Unnamed destination"}</strong><br />
            <span className="text-zinc-400">Event filter: {route.eventFilter || "All events"} · {route.contractMode || "Default contract"}</span>
          </li>)}
        </ul>
      ) : <p className="text-zinc-400">No simulated routes are configured for this source.</p>}
      {onOpenRouting && <button type="button" className={sourceButton} onClick={onOpenRouting}>Manage source and routing</button>}
    </section>
    <section className={sourceCard} aria-label="Recent deliveries">
      <h3 className="text-sm font-semibold">Recent deliveries</h3>
      {events.length ? (
        <ul className="space-y-2">{events.slice(0, 5).map(event => <li key={event.id} className="flex items-center gap-2">
          {onSelectEvent ? <button type="button" className={sourceButton} onClick={() => onSelectEvent(event.id)}>{event.eventType}</button> : event.eventType}
          <StatusPill status={event.status} />
        </li>)}</ul>
      ) : <p className="text-zinc-400">No simulated deliveries linked to this source yet.</p>}
    </section>
  </section>;
}
