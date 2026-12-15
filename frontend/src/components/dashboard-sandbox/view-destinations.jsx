import { RefreshCw, Eye, EyeOff, Plus, Play, Pause, Send } from "lucide-react";
import { StatusPill } from "./primitives";

export function SandboxDestinations({ endpoints, revealedSecrets, setRevealedSecrets, setShowAddDestModal, currentPlan, triggerToast, handleToggleEndpoint, handleRotateEndpointSecret }) {
  return (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <p className="text-xs text-zinc-400">
                    Using <strong className="text-zinc-100 font-mono">{endpoints.length}</strong> of{' '}
                    <span className="font-mono">{currentPlan.destinationLimit}</span> destinations on{' '}
                    {currentPlan.name} plan
                  </p>
                </div>
                <button
                  onClick={() => setShowAddDestModal(true)}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                >
                  <Plus className="w-3.5 h-3.5" />
                  Register Destination
                </button>
              </div>

              <div className="space-y-3">
                {endpoints.map((ep) => {
                  const isRevealed = !!revealedSecrets[ep.id];
                  return (
                    <div
                      key={ep.id}
                      className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div>
                          <div className="flex items-center gap-2.5">
                            <h3 className="text-sm font-semibold text-zinc-100">{ep.name}</h3>
                            <StatusPill status={ep.status} />
                            <StatusPill status={ep.circuitState} />
                          </div>
                          <p className="font-mono text-xs text-zinc-400 mt-1">{ep.url}</p>
                        </div>

                        <div className="flex items-center gap-2">
                          <button
                            onClick={() =>
                              triggerToast(
                                'Synthetic Test Dispatched',
                                `Sent signed test webhook (webhook.test) to ${ep.name}.`
                              )
                            }
                            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700/80 text-xs text-zinc-200 cursor-pointer"
                          >
                            <Send className="w-3 h-3 text-indigo-400" />
                            Test
                          </button>
                          <button
                            onClick={() => handleToggleEndpoint(ep.id)}
                            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700/80 text-xs text-zinc-200 cursor-pointer"
                          >
                            {ep.status === 'Paused' ? (
                              <>
                                <Play className="w-3 h-3 text-emerald-400" />
                                Resume
                              </>
                            ) : (
                              <>
                                <Pause className="w-3 h-3 text-amber-400" />
                                Pause
                              </>
                            )}
                          </button>
                        </div>
                      </div>

                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 pt-1 text-xs">
                        <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                          <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                            Success / Latency
                          </span>
                          <span className="font-mono text-zinc-200 mt-0.5 block">
                            {ep.successRate}% • {ep.avgLatency}ms
                          </span>
                        </div>
                        <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                          <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                            Rate & Concurrency
                          </span>
                          <span className="font-mono text-zinc-200 mt-0.5 block">
                            {ep.rateLimit} • {ep.concurrency}
                          </span>
                        </div>
                        <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                          <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                            Queue / Oldest Age
                          </span>
                          <span className="font-mono text-zinc-200 mt-0.5 block">
                            {ep.queueDepth} queued • {ep.oldestPending}
                          </span>
                        </div>
                        <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800 flex items-center justify-between gap-2">
                          <div className="min-w-0">
                            <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                              HMAC Signing Secret
                            </span>
                            <span className="font-mono text-[11px] text-zinc-300 truncate block mt-0.5">
                              {isRevealed ? ep.secret : 'demo_signing_••••••••••••••••••••'}
                            </span>
                          </div>
                          <div className="flex items-center gap-1 shrink-0">
                            <button
                              onClick={() =>
                                setRevealedSecrets((prev) => ({ ...prev, [ep.id]: !prev[ep.id] }))
                              }
                              className="p-1 text-zinc-400 hover:text-zinc-200 cursor-pointer"
                              title="Toggle Secret Visibility"
                            >
                              {isRevealed ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
                            </button>
                            <button
                              onClick={() => handleRotateEndpointSecret(ep.id)}
                              className="p-1 text-zinc-400 hover:text-amber-300 cursor-pointer"
                              title="Rotate Signing Secret"
                            >
                              <RefreshCw className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          );
}
