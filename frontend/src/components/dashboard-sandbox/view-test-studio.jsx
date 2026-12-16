import { useState } from "react";
import { Send } from "lucide-react";

export function SandboxTestStudio({ endpoints, sources, testDestId, setTestDestId, testSource, setTestSource, testEventType, setTestEventType, testSimulateStatus, setTestSimulateStatus, testPayloadJson, setTestPayloadJson, handleDispatchTestWebhook }) {
  const [review, setReview] = useState(false);
  const hasDestination = endpoints.length > 0;
  const destinationId = endpoints.find((endpoint) => endpoint.id === testDestId)?.id ?? endpoints[0]?.id ?? "";
  return (
            <form
              onSubmit={event => {
                event.preventDefault();
                if (!hasDestination) { handleDispatchTestWebhook(event); return; }
                setReview(true);
              }}
              className="grid grid-cols-1 lg:grid-cols-3 gap-6 text-xs"
            >
              <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4">
                <h2 className="text-sm font-semibold text-zinc-100">Delivery Parameters</h2>

                <div>
                  <label htmlFor="hs-sandbox-test-destination" className="text-zinc-400 block mb-1">Target Destination</label>
                  <select
                    id="hs-sandbox-test-destination"
                    value={destinationId}
                    disabled={!hasDestination}
                    aria-describedby={hasDestination ? undefined : "hs-sandbox-test-destination-empty"}
                    onChange={(e) => setTestDestId(e.target.value)}
                    className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                  >
                    {!hasDestination && <option value="">No destinations</option>}
                    {endpoints.map((ep) => (
                      <option key={ep.id} value={ep.id}>
                        {ep.name}
                      </option>
                    ))}
                  </select>
                  {!hasDestination && <p id="hs-sandbox-test-destination-empty" className="mt-2 text-zinc-400">
                    Add a destination in Test Mode before dispatching.
                  </p>}
                </div>

                <div>
                  <label className="text-zinc-400 block mb-1">Originating Source</label>
                  <select
                    value={testSource}
                    onChange={(e) => setTestSource(e.target.value)}
                    className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                  >
                    <option value="Stripe">Stripe</option>
                    <option value="Paystack">Paystack</option>
                    <option value="GitHub">GitHub</option>
                    <option value="Resend">Resend</option>
                    <option value="Internal">Internal Outbound API</option>
                    {sources.map(source => <option value={source.id} key={source.id}>{source.name}</option>)}
                  </select>
                </div>

                <div>
                  <label className="text-zinc-400 block mb-1">Event Type</label>
                  <input
                    type="text"
                    value={testEventType}
                    onChange={(e) => setTestEventType(e.target.value)}
                    className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-indigo-300"
                  />
                </div>

                <div>
                  <label htmlFor="hs-test-receiver-status" className="text-zinc-400 block mb-1">Simulated Receiver Response</label>
                  <select
                    id="hs-test-receiver-status"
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
                  disabled={!hasDestination}
                  className="w-full py-2.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 font-medium text-white flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  <Send className="w-3.5 h-3.5" />
                  Review signed test
                </button>
                {review && hasDestination && <div role="region" aria-label="Review simulated signed test" className="rounded-lg border border-zinc-700 p-3 space-y-2">
                  <p>Simulate sending to <strong>{endpoints.find(endpoint => endpoint.id === destinationId)?.name}</strong>. No outbound request will be sent.</p>
                  <button type="button" className="rounded-lg bg-indigo-600 px-3 py-2 text-white"
                    onClick={() => { setReview(false); handleDispatchTestWebhook(); }}>Send signed test</button>
                  <button type="button" className="px-3 py-2" onClick={() => setReview(false)}>Cancel</button>
                </div>}
              </div>

              <div className="lg:col-span-2 p-5 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-col space-y-2">
                <div className="flex items-center justify-between">
                  <span className="font-mono text-[11px] uppercase text-zinc-400">
                    JSON Event Payload
                  </span>
                  <span className="font-mono text-[11px] text-emerald-400">
                    Auto-signed with HMAC-SHA256
                  </span>
                </div>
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
