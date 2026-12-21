/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { Sparkles } from 'lucide-react';
import { SupportTickets } from './support-tickets';

export function SupportSection({
  supportReply, supportPrompt, setSupportPrompt, setSupportReply, activeProject, activeEnvironment, events, autoReplayEnabledCount, endpoints, supportTickets, setSupportTickets, activeProjectId,
}) {
  return (
                  <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
                    <div className="lg:col-span-2 p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4">
                      <div className="flex items-center gap-2">
                        <Sparkles className="w-4 h-4 text-indigo-400" />
                        <h2 className="text-sm font-semibold text-zinc-100">
                          HookStride AI Diagnostics Assistant
                        </h2>
                      </div>
                      <div className="p-3.5 rounded-lg bg-[#09090b] border border-zinc-800 text-xs text-zinc-300 leading-relaxed">
                        {supportReply}
                      </div>
                      <form
                        onSubmit={(e) => {
                          e.preventDefault();
                          if (!supportPrompt.trim()) return;
                          setSupportReply(
                            `Diagnostic summary for "${supportPrompt}": Project "${
                              activeProject?.name || "Workspace"
                            }" is running in ${activeEnvironment} mode with ${events.length} indexed events and ${autoReplayEnabledCount}/${endpoints.length} endpoints opted into Auto-Replay.`,
                          );
                          setSupportPrompt("");
                        }}
                        className="flex gap-2"
                      >
                        <input
                          type="text"
                          value={supportPrompt}
                          onChange={(e) => setSupportPrompt(e.target.value)}
                          placeholder="Ask about delivery errors, auto-replay policies, HMAC verification..."
                          className="flex-1 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-xs text-zinc-100 focus:outline-none focus:border-indigo-500/60"
                        />
                        <button
                          type="submit"
                          className="px-4 py-2 rounded-lg bg-indigo-500 hover:bg-indigo-400 text-xs font-medium text-white cursor-pointer"
                        >
                          Ask AI
                        </button>
                      </form>
                    </div>

                    <SupportTickets
                      key={activeEnvironment}
                      tickets={supportTickets}
                      setTickets={setSupportTickets}
                      projectId={activeProjectId}
                      environment={activeEnvironment}
                    />
                  </div>
  );
}
