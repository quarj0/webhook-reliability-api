import { X } from "lucide-react";
import { readSandboxAutoReplay, SandboxAutoReplayControls } from "./view-destinations";

export function SandboxShowAddDestModal({ setShowAddDestModal, newDestName, setNewDestName, newDestUrl, setNewDestUrl, handleCreateDestination, newDestinationAutoReplay, setNewDestinationAutoReplay, canAutoReplay = false }) {
  return (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <form
            onSubmit={handleCreateDestination}
            role="dialog"
            aria-modal="true"
            aria-labelledby="sandbox-new-destination"
            className="w-full max-w-md rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <h3 id="sandbox-new-destination" className="text-sm font-semibold text-zinc-100">Register Outbound Destination</h3>
              <button
                type="button"
                onClick={() => setShowAddDestModal(false)}
                className="text-zinc-500 hover:text-zinc-300 cursor-pointer"
                aria-label="Close"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="space-y-3 text-xs">
              <div>
                <label htmlFor="sandbox-new-destination-name" className="text-zinc-400 block mb-1">Destination Name</label>
                <input
                  id="sandbox-new-destination-name"
                  type="text"
                  required
                  value={newDestName}
                  onChange={(e) => setNewDestName(e.target.value)}
                  placeholder="e.g. Analytics Warehouse Hook"
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                />
              </div>
              <div>
                <label htmlFor="sandbox-new-destination-url" className="text-zinc-400 block mb-1">HTTPS Receiver URL</label>
                <input
                  id="sandbox-new-destination-url"
                  type="url"
                  required
                  value={newDestUrl}
                  onChange={(e) => setNewDestUrl(e.target.value)}
                  placeholder="https://api.yourdomain.com/webhooks/hookstride"
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-100"
                />
              </div>
              <SandboxAutoReplayControls registration canAutoReplay={canAutoReplay}
                policy={readSandboxAutoReplay({ autoReplay: newDestinationAutoReplay })}
                onChange={patch => setNewDestinationAutoReplay?.(current => ({ ...readSandboxAutoReplay({ autoReplay: current }), ...patch }))}
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowAddDestModal(false)}
                className="px-3 py-1.5 rounded-lg bg-zinc-900 text-xs text-zinc-400 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="px-4 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
              >
                Create Destination
              </button>
            </div>
          </form>
        </div>
      );
}
