/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { ConnectionsSection } from './connections-section';
import { RoutingPreview } from './routing-preview';
import { PlanUpgradeNotice, usePreviewPlanRestriction } from './plan-upgrade';
import { LiveRoutingPanel } from './live-routing-panel';

export function RoutingSection({
  connectionsOnly, live, sources, endpoints, connections, setConnections, scope, projectId, onRouteChange,
  transformInputJson, setTransformInputJson, transformEnvelopeMode,
  setTransformEnvelopeMode, transformTopicRename, setTransformTopicRename,
  transformedOutputPreview,
}) {
  const transformLocked = usePreviewPlanRestriction("payload_transformations");
  if (live) return <LiveRoutingPanel key={scope} projectId={projectId} showPreview={!connectionsOnly} onChanged={onRouteChange}/>;
  return (
                  <div className="space-y-4">
                    <ConnectionsSection
                      key={"routing:" + scope}
                      sources={sources}
                      destinations={endpoints}
                      connections={connections}
                      setConnections={setConnections}
                    />
                    <RoutingPreview
                      key={scope}
                      sources={sources}
                      destinations={endpoints}
                      connections={connections}
                    />

                    {!live && <PlanUpgradeNotice feature="payload_transformations" />}
                    <fieldset disabled={transformLocked} className="contents">
                    <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-wrap items-center gap-3 text-xs">
                      <div>
                        <label
                          htmlFor="transform-contract-mode"
                          className="text-zinc-400 mr-2"
                        >
                          Contract Mode:
                        </label>
                        <select
                          id="transform-contract-mode"
                          value={transformEnvelopeMode}
                          onChange={(e) =>
                            setTransformEnvelopeMode(e.target.value)
                          }
                          className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-1.5 text-zinc-100"
                        >
                          <option value="envelope">
                            Normalized Envelope Mapping
                          </option>
                          <option value="passthrough">
                            Raw Payload Passthrough
                          </option>
                        </select>
                      </div>
                      {transformEnvelopeMode === "envelope" && (
                        <div className="flex items-center gap-2">
                          <label
                            htmlFor="transform-mapped-topic"
                            className="text-zinc-400"
                          >
                            Mapped Topic:
                          </label>
                          <input
                            id="transform-mapped-topic"
                            type="text"
                            value={transformTopicRename}
                            onChange={(e) =>
                              setTransformTopicRename(e.target.value)
                            }
                            className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-1.5 font-mono text-indigo-300"
                          />
                        </div>
                      )}
                    </div>

                    <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                      <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-2">
                        <div className="text-xs font-mono uppercase text-zinc-400">
                          Editable Raw Input JSON
                        </div>
                        <textarea
                          rows={10}
                          value={transformInputJson}
                          onChange={(e) =>
                            setTransformInputJson(e.target.value)
                          }
                          className="w-full p-3 rounded-lg bg-[#09090b] border border-zinc-800 font-mono text-[11px] text-zinc-300 focus:outline-none focus:border-indigo-500/60"
                        />
                      </div>
                      <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-2">
                        <div className="text-xs font-mono uppercase text-indigo-300">
                          Live Transformed Output Preview
                        </div>
                        <pre className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 font-mono text-[11px] text-emerald-300 overflow-x-auto h-[218px]">
                          {live || transformLocked ? "—" : transformedOutputPreview}
                        </pre>
                      </div>
                    </div>
                    </fieldset>
                  </div>
  );
}
