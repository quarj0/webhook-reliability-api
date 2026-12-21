/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { sourceProviderDisplayName } from './native-source-catalog';
import { Send } from 'lucide-react';
import { CompactSelect } from './compact-select';
export function TestStudioSection({
  previewProviderGroups,
  handleDispatchTestWebhook, endpoints, testDestId, setTestDestId,
  canDestination, setShowAddDestModal, testSource, setTestSource, testEventType,
  setTestEventType, testSimulateStatus, setTestSimulateStatus, testPayloadJson,
  setTestPayloadJson, isSandboxEnv,
}) {
  return (
          <form
            onSubmit={handleDispatchTestWebhook}
            className="grid grid-cols-1 lg:grid-cols-3 gap-6 text-xs"
          >
            <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4">
              <h2 className="text-sm font-semibold text-zinc-100">Delivery Parameters</h2>

              <div>
                <label className="text-zinc-400 block mb-1">Target Destination</label>
                {endpoints.length > 0 ? (
                  <CompactSelect label="Target Destination" value={testDestId} onChange={setTestDestId}
                    groups={[{ options: endpoints.map(ep => ({ value: ep.id, label: ep.name, disabled: ep.status === 'Paused' })) }]}
                  />
                ) : (
                  <div className="p-2.5 rounded-lg bg-[#09090b] border border-dashed border-zinc-800 text-zinc-400 flex items-center justify-between">
                    <span>No destinations configured</span>
                    <button
                      type="button"
                      disabled={!canDestination('create')}
                  onClick={() => setShowAddDestModal(true)}
                      className="text-indigo-400 hover:text-indigo-300 font-mono cursor-pointer"
                    >
                      + Add
                    </button>
                  </div>
                )}
              </div>

              <div>
                <label className="text-zinc-400 block mb-1">Originating Source</label>
                <CompactSelect label="Originating Source" value={testSource} onChange={setTestSource}
                  groups={[
                    ...(isSandboxEnv ? previewProviderGroups : [{ providers: ['Stripe', 'Paystack', 'GitHub', 'Resend'] }])
                      .map(group => ({
                        label: 'label' in group ? group.label : undefined,
                        options: group.providers.map(provider => ({ value: provider, label: sourceProviderDisplayName(provider) })),
                      })),
                    { label: isSandboxEnv ? 'Other' : 'API', options: [{ value: 'Internal', label: 'Internal Outbound API' }] },
                  ]}
                />
              </div>

              <div>
                <label className="text-zinc-400 block mb-1">Event Type</label>
                <input aria-label="Event Type"
                  type="text"
                  value={testEventType}
                  onChange={(e) => setTestEventType(e.target.value)}
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-indigo-300"
                />
              </div>

              <div>
                <label className="text-zinc-400 block mb-1">Simulated Receiver Response</label>
                <select aria-label="Simulated Receiver Response"
                  value={testSimulateStatus}
                  onChange={(e) => setTestSimulateStatus(e.target.value)}
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-200"
                >
                  <option value="200">HTTP 200 OK (Delivered)</option>
                  <option value="429">HTTP 429 Too Many Requests (Retrying)</option>
                  <option value="503">HTTP 503 Service Unavailable (DLQ)</option>
                </select>
              </div>

              <button
                type="submit"
                className="w-full py-2.5 rounded-lg bg-indigo-500 hover:bg-indigo-400 font-medium text-white flex items-center justify-center gap-1.5 cursor-pointer"
              >
                <Send className="w-3.5 h-3.5" />
                Dispatch Signed Test Event
              </button>
            </div>

            <div className="lg:col-span-2 p-5 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-col space-y-2">
              <div className="flex items-center justify-between">
                <span className="font-mono text-[11px] uppercase text-zinc-400">
                  JSON Event Payload
                </span>
                <span className="font-mono text-[11px] text-emerald-400">
                  {isSandboxEnv ? 'Simulated signature' : 'Auto-signed with HMAC-SHA256'}
                </span>
              </div>
              {isSandboxEnv && <p className="text-xs text-zinc-400">No network delivery or provider signature verification takes place in this simulation.</p>}
              <textarea
                rows={14}
                value={testPayloadJson}
                onChange={(e) => setTestPayloadJson(e.target.value)}
                className="flex-1 w-full p-3.5 rounded-lg bg-[#09090b] border border-zinc-800 font-mono text-xs text-emerald-300 focus:outline-none focus:border-indigo-500/60"
              />
            </div>
          </form>
  );
}
