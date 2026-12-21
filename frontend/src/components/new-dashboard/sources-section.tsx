/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { sourceProviderDisplayName } from './native-source-catalog';
import { Check, Copy, Plus, Search, Trash2 } from 'lucide-react';
import { ConnectionsSection } from './connections-section';
import { NativeSourceForm } from './native-source-form';
import { SourceCatalogDialog } from './source-catalog-dialog';
import { HighlightText, StatusPill } from './ui-primitives';

export function SourcesSection({
  sourceCatalog, previewProviders, activeProjectId, liveResources,
  handlePopulateScaleSources, isSandboxEnv, sources, live, setShowAddSourceModal,
  sourceProviderCounts, setSourceProviderFilter, setSourcePage, sourceProviderFilter,
  sourceQuery, setSourceQuery, sourceStatusFilter, setSourceStatusFilter,
  sourceSortBy, setSourceSortBy, sourceViewMode, setSourceViewMode,
  paginatedSources, copyToClipboard, copiedId, setSources, canRenameSource,
  setResourceEdit, setResourceDelete, filteredSources, SOURCES_PER_PAGE,
  sourcePage, totalSourcePages, endpoints, connections, setConnections, scope,
}) {
  const availableManaged = live && !liveResources?.loading ? liveResources?.nativeSetupProviders ?? [] : [];
  const customSetupAvailable = live && !liveResources?.loading && liveResources?.customSetupAvailable === true;
  return (
          <div className="space-y-4">
            <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-sm font-semibold text-zinc-100">
                    Inbound Webhook Sources ({sources.length})
                  </h2>
                  <p className="text-xs text-zinc-400 mt-0.5">
                    {isSandboxEnv ? 'Simulated sources. Signature methods are shown for reference.' : 'Dedicated ingestion URLs with raw payload signature verification and deduplication'}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {!isSandboxEnv && <SourceCatalogDialog groups={sourceCatalog.groups} usingFallback={sourceCatalog.usingFallback} availableManaged={customSetupAvailable ? [...availableManaged, "custom"] : availableManaged} />}
                  <button
                    type="button"
                    onClick={handlePopulateScaleSources}
                    disabled={!isSandboxEnv}
                    className="px-3 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-xs font-mono text-zinc-300 cursor-pointer"
                  >
                    {sources.some(src => src.generatedPreview === true) ? 'Remove Sample Sources' : 'Add 104 Sample Sources'}
                  </button>
                  {live ? <NativeSourceForm key={scope} projectId={activeProjectId}
                    advertised={availableManaged} customSetupAvailable={customSetupAvailable} destinations={liveResources?.destinations ?? []} refresh={liveResources.refresh} /> : <button
                    type="button"
                    disabled={!isSandboxEnv}
                    onClick={() => setShowAddSourceModal(true)}
                    className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    New Source
                  </button>}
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
                    {sourceProviderDisplayName(prov)} ({count})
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
                    placeholder="Filter sources by name, source ID (src_...), provider, or ingestion URL..."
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
                  <option value="routes">Sort: Connected {live ? 'Destinations' : 'Routes'}</option>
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
                              <span className="font-medium text-zinc-100">
                                <HighlightText text={src.name} query={sourceQuery} />
                              </span>
                              <span className="px-1.5 py-0.2 rounded bg-zinc-900 border border-zinc-800 font-mono text-[10px] text-indigo-300">
                                {sourceProviderDisplayName(src.provider)}
                              </span>
                            </div>
                            <div className="font-mono text-[10px] text-zinc-500 mt-0.5">
                              <HighlightText text={src.id} query={sourceQuery} /> •{' '}
                              {src.connectedDestinations} {live ? 'destinations' : 'routes'}
                            </div>
                          </td>
                          <td className="py-2.5 px-4 font-mono text-[11px] text-zinc-300 max-w-65">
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
                            {isSandboxEnv ? previewProviders.verification(src.provider, src.verification) : src.verification}
                          </td>
                          <td className="py-2.5 px-4 font-mono text-zinc-200">
                            {src.accepted24h.toLocaleString()}
                          </td>
                          <td className="py-2.5 px-4">
                            <StatusPill status={src.status} />
                          </td>
                          <td className="py-2.5 px-4 text-right">
                            <div className="flex justify-end gap-2">
                              <button type="button" disabled={live} onClick={() => setSources(prev => prev.map(item => item.id === src.id ? {...item,status:item.status === 'Active' ? 'Paused' : 'Active'} : item))} className="px-2.5 py-1 rounded bg-zinc-900 border border-zinc-800 text-xs text-zinc-200">{src.status === 'Active' ? 'Pause' : 'Resume'}</button>
                              <button type="button" disabled={!canRenameSource} aria-label={'Edit source '+src.name} onClick={() => setResourceEdit({kind:'source',item:src})} className="px-2.5 py-1 rounded bg-zinc-900 border border-zinc-800 text-xs text-zinc-200">Edit</button>
                              <button type="button" disabled={live} aria-label={'Delete source '+src.name} onClick={() => setResourceDelete({kind:'source',item:src})} className="px-2 py-1 rounded bg-zinc-900 border border-zinc-800 text-rose-300"><Trash2 className="w-3.5 h-3.5"/></button>
                            </div>
                          </td>
                        </tr>
                      ))}
                      {paginatedSources.length === 0 && (
                        <tr>
                          <td colSpan={6} className="py-10 text-center text-zinc-500">
                            No inbound sources registered in this environment yet.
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
                          <span className="text-sm font-semibold text-zinc-100">
                            <HighlightText text={src.name} query={sourceQuery} />
                          </span>
                          <span className="px-2 py-0.5 rounded bg-zinc-900 border border-zinc-800 text-[11px] font-mono text-indigo-300">
                            {sourceProviderDisplayName(src.provider)}
                          </span>
                        </div>
                        <p className="text-[11px] text-zinc-400 mt-1">{isSandboxEnv ? previewProviders.verification(src.provider, src.verification) : src.verification}</p>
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
                      <span className="text-emerald-400">Dedup: {live&&src.deduplication==null?'—':src.deduplication ? 'ON' : 'OFF'}</span>
                    </div>
                    <div className="flex flex-wrap gap-2 text-xs"><button type="button" disabled={live} onClick={() => setSources(prev => prev.map(item => item.id === src.id ? {...item,status:item.status === 'Active' ? 'Paused' : 'Active'} : item))} className="px-2.5 py-1.5 rounded-lg border border-zinc-800">{src.status === 'Active' ? 'Pause' : 'Resume'}</button><button type="button" disabled={!canRenameSource} aria-label={'Edit source '+src.name} onClick={() => setResourceEdit({kind:'source',item:src})} className="px-2.5 py-1.5 rounded-lg border border-zinc-800">Edit</button><button type="button" disabled={live} aria-label={'Delete source '+src.name} onClick={() => setResourceDelete({kind:'source',item:src})} className="px-2.5 py-1.5 rounded-lg border border-zinc-800 text-rose-300">Delete</button></div>
                  </div>
                ))}
              </div>
            )}

            {/* Pagination Footer */}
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

            <fieldset className="contents" disabled={live}><ConnectionsSection key={scope} sources={sources} destinations={endpoints} connections={connections} setConnections={setConnections} /></fieldset>
          </div>
  );
}
