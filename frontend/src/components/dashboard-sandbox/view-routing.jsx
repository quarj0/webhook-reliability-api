import { FeaturePendingNotice } from "./primitives";

export function SandboxRouting({ probingRoute, transformInputJson, setTransformInputJson, transformEnvelopeMode, setTransformEnvelopeMode, transformTopicRename, setTransformTopicRename, transformedOutputPreview, handleProbeEndpointReadiness }) {
  return (
            <div className="space-y-4">
              <FeaturePendingNotice
                title="Advanced Conditional Routing & Bounded JSON Transformations"
                endpointContract="POST /api/control/projects/{projectId}/route-transforms"
                description="Test your declarative JSON mappings and envelope transformations interactively below. Saving rules will bind automatically once the backend route is merged."
                onProbeEndpoint={() =>
                  handleProbeEndpointReadiness('/api/control/projects/{projectId}/route-transforms')
                }
                probing={probingRoute}
              />

              <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-wrap items-center gap-3 text-xs">
                <div>
                  <label className="text-zinc-400 mr-2">Contract Mode:</label>
                  <select
                    value={transformEnvelopeMode}
                    onChange={(e) => setTransformEnvelopeMode(e.target.value)}
                    className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-1.5 text-zinc-100"
                  >
                    <option value="envelope">Normalized Envelope Mapping</option>
                    <option value="passthrough">Raw Payload Passthrough</option>
                  </select>
                </div>
                {transformEnvelopeMode === 'envelope' && (
                  <div className="flex items-center gap-2">
                    <label className="text-zinc-400">Mapped Topic:</label>
                    <input
                      type="text"
                      value={transformTopicRename}
                      onChange={(e) => setTransformTopicRename(e.target.value)}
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
                    onChange={(e) => setTransformInputJson(e.target.value)}
                    className="w-full p-3 rounded-lg bg-[#09090b] border border-zinc-800 font-mono text-[11px] text-zinc-300 focus:outline-none focus:border-indigo-500/60"
                  />
                </div>
                <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-2">
                  <div className="text-xs font-mono uppercase text-indigo-300">
                    Live Transformed Output Preview
                  </div>
                  <pre className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 font-mono text-[11px] text-emerald-300 overflow-x-auto h-[218px]">
                    {transformedOutputPreview}
                  </pre>
                </div>
              </div>
            </div>
          );
}
