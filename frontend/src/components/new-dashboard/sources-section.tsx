/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { useEffect, useState } from 'react';
import { sourceProviderDisplayName } from './native-source-catalog';
import { Check, Copy, Plus, Search, Trash2 } from 'lucide-react';
import { ConnectionsSection } from './connections-section';
import { LocalPreviewGuide } from "../local-preview-guide";
import { verifyLocalPreview } from "@/lib/local-preview";
import { LiveRoutingPanel } from './live-routing-panel';
import { NativeSourceForm } from './native-source-form';
import { HighlightText, StatusPill } from './ui-primitives';

export function SourcesSection({
  previewProviders, activeProjectId, liveResources,
  handlePopulateScaleSources, isSandboxEnv, sources, live, setShowAddSourceModal,
  sourceProviderCounts, setSourceProviderFilter, setSourcePage, sourceProviderFilter,
  sourceQuery, setSourceQuery, sourceStatusFilter, setSourceStatusFilter,
  sourceSortBy, setSourceSortBy, sourceViewMode, setSourceViewMode,
  paginatedSources, copyToClipboard, copiedId, setSources, canRenameSource,
  setResourceEdit, setResourceDelete, filteredSources, SOURCES_PER_PAGE,
  sourcePage, totalSourcePages, endpoints, connections, setConnections, scope,
}) {
  const [sourceLifecycleAvailable,setSourceLifecycleAvailable]=useState(false);
  const [sourceMutation,setSourceMutation]=useState(null);
  const [sourceDelete,setSourceDelete]=useState(null);
  const [sourceNotice,setSourceNotice]=useState('');
  const [sourceError,setSourceError]=useState('');
  useEffect(()=>{
    if(!live||!activeProjectId)return;
    const controller=new AbortController();
    fetch('/api/dashboard/routing?'+new URLSearchParams({project:activeProjectId}),{cache:'no-store',signal:controller.signal})
      .then(async response=>{const data=await response.json();if(!controller.signal.aborted&&response.ok)setSourceLifecycleAvailable(data.capabilities?.sourceLifecycle===true);})
      .catch(()=>{});
    return ()=>controller.abort();
  },[live,activeProjectId,sources.length]);
  async function sourceAction(action,src,extras={}){
    const response=await fetch('/api/dashboard/routing',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,project_id:activeProjectId,source_id:src.id,...extras}),cache:'no-store'});
    const data=await response.json().catch(()=>null);
    if(!response.ok||!data)throw Error(data?.detail||'Source lifecycle unavailable.');
    return data;
  }
  async function changeSource(src){
    if(!live){setSources(prev=>prev.map(item=>item.id===src.id?{...item,status:item.status==='Active'?'Paused':'Active'}:item));return;}
    if(!sourceLifecycleAvailable||sourceMutation)return;
    setSourceError('');setSourceNotice('');
    setSourceMutation({id:src.id});
    try{
      const result=await sourceAction('source_toggle',src,{is_active:src.status!=='Active'});
      if(result.acknowledged){setSourceNotice('Source state acknowledged by the delivery runtime.');setSourceMutation(null);}
      else{setSourceNotice('Saved. Waiting for the exact source revision to be acknowledged.');setSourceMutation({id:src.id,revision:result.revision,is_active:result.is_active});}
      liveResources.refresh();
    }catch(error){setSourceError(error.message);setSourceMutation(null);liveResources.refresh();}
  }
  useEffect(()=>{
    if(!sourceMutation?.revision)return;
    let cancelled=false,timer,attempts=0;
    async function check(){
      try{
        const result=await sourceAction('source_state',{id:sourceMutation.id});
        if(cancelled)return;
        if(result.revision!==sourceMutation.revision){setSourceNotice('A newer source revision exists. Refreshing the saved state.');setSourceMutation(null);liveResources.refresh();return;}
        if(result.acknowledged&&result.is_active===sourceMutation.is_active){setSourceNotice('Source state acknowledged by the delivery runtime.');setSourceMutation(null);liveResources.refresh();return;}
      }catch{/* A transport error cannot acknowledge the saved revision. */}
      if(!cancelled&&++attempts<8)timer=setTimeout(check,2500);
    }
    timer=setTimeout(check,1800);
    return ()=>{cancelled=true;if(timer)clearTimeout(timer);};
    // Exact project and source revision own this polling session.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  },[activeProjectId,sourceMutation]);
  async function deleteSource(){
    if(!sourceDelete||sourceMutation||!sourceLifecycleAvailable)return;
    setSourceMutation({id:sourceDelete.id});setSourceError('');setSourceNotice('');
    try{
      const result=await sourceAction('source_delete',sourceDelete);
      if(result.id!==sourceDelete.id||result.deleted!==true)throw Error('Source deletion could not be verified.');
      setSourceDelete(null);setSourceNotice('Source removed.');liveResources.refresh();
    }catch(error){setSourceError(error.message);liveResources.refresh();}
    finally{setSourceMutation(null);}
  }
  function openSourceDelete(src){
    if(!live){setResourceDelete({kind:'source',item:src});return;}
    setSourceError('');setSourceDelete(src);
  }
  const [previewCheck,setPreviewCheck]=useState(null);
  const [previewAttempt,retryPreview]=useState(0);
  const previewScope = liveResources.scopeKey;
  const previewEnabled=live && !!previewScope && liveResources.sourcesConfirmed && liveResources.sourceCapabilities?.localPreview===true;
  useEffect(()=>{
    setPreviewCheck(null);
    if(!previewEnabled||!activeProjectId)return;
    const controller=new AbortController();
    verifyLocalPreview(signal=>fetch("/api/dashboard/live?section=local-preview&project="+encodeURIComponent(activeProjectId),{cache:"no-store",signal}),controller.signal)
      .then(result=>{
        if(!controller.signal.aborted)setPreviewCheck({scope:previewScope,result});
      });
    return ()=>controller.abort();
  },[previewEnabled,previewScope,activeProjectId,previewAttempt]);
  const awaitingSources = live && !liveResources.sourcesConfirmed;
  const loadingSources = awaitingSources && !liveResources.missingPrimary;
  const filtered = sourceQuery.trim() || sourceProviderFilter !== "All" || sourceStatusFilter !== "All";
  const emptyState = loadingSources ? (
    <div role="status" aria-label="Loading sources" className={sourceViewMode === 'grid' ? 'grid md:grid-cols-2 gap-4' : 'space-y-5'}>
      {[0, 1].map(row => sourceViewMode === 'grid' ? (
        <div key={row} aria-hidden="true" className="rounded-xl border border-zinc-800 bg-[#111113] p-4 space-y-4">
          <div className="hs-source-shimmer h-4 w-2/5 rounded" />
          <div className="hs-source-shimmer h-3 w-5/6 rounded" />
          <div className="hs-source-shimmer h-3 w-1/3 rounded" />
        </div>
      ) : (
        <div key={row} aria-hidden="true" className="grid grid-cols-[2fr_3fr_1.5fr_1fr_1fr_1fr] gap-6 items-center">
          {['w-4/5','w-full','w-3/4','w-1/2','w-4/5','w-full'].map((width,index) =>
            <div key={index} className={'hs-source-shimmer h-3 rounded ' + width} />)}
        </div>
      ))}
    </div>
  ) : awaitingSources ? "Sources unavailable."
    : filtered ? "No sources match your filters." : "No inbound sources registered in this environment yet.";
  const availableManaged = live && liveResources?.sourcesConfirmed ? liveResources?.nativeSetupProviders ?? [] : [];
  const customSetupAvailable = live && liveResources?.sourcesConfirmed && liveResources?.customSetupAvailable === true;
  return (
          <div className="space-y-4">
            <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-sm font-semibold text-zinc-100">
                    Inbound Webhook Sources {awaitingSources ? null : <>({liveResources.sourcePagination?.count ?? sources.length})</>}
                  </h2>
                  <p className="text-xs text-zinc-400 mt-0.5">
                    {isSandboxEnv ? 'Simulated sources. Signature methods are shown for reference.' : 'Dedicated ingestion URLs with raw payload signature verification and deduplication'}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {isSandboxEnv && !live && <button
                    type="button"
                    onClick={handlePopulateScaleSources}
                    className="px-3 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-xs font-mono text-zinc-300 cursor-pointer"
                  >
                    {sources.some(src => src.generatedPreview === true) ? 'Remove Sample Sources' : 'Add 104 Sample Sources'}
                  </button>}
                  {live ? <NativeSourceForm key={scope} projectId={activeProjectId}
                    shopify={liveResources.shopifyAvailable} advertised={availableManaged} customSetupAvailable={customSetupAvailable}
                    referenceSetupAvailable={liveResources?.referenceSetupAvailable === true} destinations={liveResources?.destinations ?? []} refresh={liveResources.refresh} /> : <button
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
                      if (sourceProviderFilter === prov) return;
                      setSourceProviderFilter(prov);
                      setSourcePage(1);
                    }}
                    className={`px-2.5 py-1 rounded-lg text-xs font-mono shrink-0 border transition-colors cursor-pointer ${
                      sourceProviderFilter === prov
                        ? 'bg-indigo-600/20 text-indigo-200 border-indigo-500/40'
                        : 'bg-[#09090b] text-zinc-400 border-zinc-800 hover:text-zinc-200'
                    }`}
                  >
                    {sourceProviderDisplayName(prov)}{!awaitingSources && <> ({count})</>}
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
                  onChange={(e) => {setSourceSortBy(e.target.value);setSourcePage(1);}}
                  className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-2 text-xs text-zinc-300 cursor-pointer"
                >
                  <option value="volume">Sort: 24h Volume (High → Low)</option>
                  <option value="routes">Sort: Connected {live ? 'Destinations' : 'Routes'}</option>
                  <option value="name">Sort: Name (A → Z)</option>
                </select>

                {live&&sourceSortBy==="volume"&&liveResources.sourcePagination?.sortApplied==="name"&&
                  <span className="text-xs text-zinc-400">Name order for large inventory; filter for volume order.</span>}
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

            {sourceViewMode === 'grid' && loadingSources ? emptyState : sourceViewMode === 'grid' && !paginatedSources.length ? (
              <div className="rounded-xl bg-[#111113] border border-zinc-800/90 py-10 text-center text-xs text-zinc-500">{emptyState}</div>
            ) : sourceViewMode === 'table' ? (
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
                              <button type="button" disabled={live&&(!sourceLifecycleAvailable||!!sourceMutation)} onClick={() => changeSource(src)} className="px-2.5 py-1 rounded bg-zinc-900 border border-zinc-800 text-xs text-zinc-200">{src.status === 'Active' ? 'Pause' : 'Resume'}</button>
                              <button type="button" disabled={!canRenameSource} aria-label={'Edit source '+src.name} onClick={() => setResourceEdit({kind:'source',item:src})} className="px-2.5 py-1 rounded bg-zinc-900 border border-zinc-800 text-xs text-zinc-200">Edit</button>
                              <button type="button" disabled={live&&(!sourceLifecycleAvailable||!!sourceMutation||src.status!=='Paused')} aria-label={'Delete source '+src.name} onClick={() => openSourceDelete(src)} className="px-2 py-1 rounded bg-zinc-900 border border-zinc-800 text-rose-300"><Trash2 className="w-3.5 h-3.5"/></button>
                            </div>
                          </td>
                        </tr>
                      ))}
                      {paginatedSources.length === 0 && (
                        <tr>
                          <td colSpan={6} className="py-10 text-center text-zinc-500">
                            {emptyState}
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
                    <div className="flex flex-wrap gap-2 text-xs"><button type="button" disabled={live&&(!sourceLifecycleAvailable||!!sourceMutation)} onClick={() => changeSource(src)} className="px-2.5 py-1.5 rounded-lg border border-zinc-800">{src.status === 'Active' ? 'Pause' : 'Resume'}</button><button type="button" disabled={!canRenameSource} aria-label={'Edit source '+src.name} onClick={() => setResourceEdit({kind:'source',item:src})} className="px-2.5 py-1.5 rounded-lg border border-zinc-800">Edit</button><button type="button" disabled={live&&(!sourceLifecycleAvailable||!!sourceMutation||src.status!=='Paused')} aria-label={'Delete source '+src.name} onClick={() => openSourceDelete(src)} className="px-2.5 py-1.5 rounded-lg border border-zinc-800 text-rose-300">Delete</button></div>
                  </div>
                ))}
              </div>
            )}

            {/* Pagination Footer */}
            {!awaitingSources && <div className="px-4 py-3 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-wrap items-center justify-between gap-3 text-xs text-zinc-400">
              <span>
                Showing{' '}
                <strong className="font-mono text-zinc-100">
                  {(liveResources.sourcePagination?.count??filteredSources.length) === 0 ? 0 : (sourcePage - 1) * SOURCES_PER_PAGE + 1}–
                  {Math.min(sourcePage * SOURCES_PER_PAGE, liveResources.sourcePagination?.count??filteredSources.length)}
                </strong>{' '}
                of <strong className="font-mono text-zinc-100">{liveResources.sourcePagination?.count??filteredSources.length}</strong>{' '}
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
            </div>}

            {sourceNotice&&<p role="status" data-testid="source-lifecycle-notice" className="p-3 text-xs text-zinc-300">{sourceNotice}{sourceMutation?.revision&&<button type="button" className="ml-2 text-indigo-300 underline" onClick={()=>setSourceMutation({...sourceMutation})}>Check publication</button>}</p>}
            {sourceError&&!sourceDelete&&<p role="alert" className="p-3 text-xs text-rose-300">{sourceError}</p>}
            {sourceDelete&&<div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><div role="dialog" aria-modal="true" aria-label="Delete source" className="w-full max-w-md p-5 space-y-4 rounded-xl bg-[#111113] border border-zinc-800">
              <h3 className="text-sm font-semibold">Delete source?</h3><p className="text-xs text-zinc-400">{sourceDelete.name} and its future routing configuration will be removed only after the delivery runtime acknowledges its pause and confirms that no retained history or dependencies remain.</p>
              {sourceError&&<p role="alert" className="text-xs text-rose-300">{sourceError}</p>}
              <div className="flex justify-end gap-2"><button type="button" disabled={!!sourceMutation} onClick={()=>setSourceDelete(null)} className="px-3 py-2 rounded border border-zinc-800 text-xs">Cancel</button><button type="button" disabled={!!sourceMutation} onClick={deleteSource} className="px-3 py-2 rounded bg-rose-600 text-xs text-white disabled:opacity-40">Confirm Deletion</button></div>
            </div></div>}
            {live ? <LiveRoutingPanel key={"routing-"+scope} projectId={activeProjectId} onChanged={liveResources.refresh} resourceRevision={String(liveResources.revision)} /> : <ConnectionsSection key={scope} sources={sources} destinations={endpoints} connections={connections} setConnections={setConnections} />}
            {live && activeProjectId && <LocalPreviewGuide environment={liveResources.sourceCapabilities?.previewEnvironment} key={"preview-"+previewScope} projectId={activeProjectId}
              status={loadingSources ? "checking" : awaitingSources ? "unavailable" : !previewEnabled ? "restricted" :
                previewCheck?.scope!==previewScope ? "checking" : previewCheck.result.available ? "ready" :
                previewCheck.result.reason === "restricted" ? "restricted" : previewCheck.result.reason === "session" ? "session" : "unavailable"}
              retry={()=>awaitingSources ? liveResources.refresh() : retryPreview(n=>n+1)}
              sources={sources.map(src=>({...src,provider:src.providerId}))}/>}
          </div>
  );
}
