import { X } from "lucide-react";

export function SandboxShowAddSourceModal({ setShowAddSourceModal, newSourceName, setNewSourceName, newSourceProvider, setNewSourceProvider, handleCreateSource }) {
  return (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <form
            onSubmit={handleCreateSource}
            className="w-full max-w-md rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-zinc-100">Create Inbound Webhook Source</h3>
              <button
                type="button"
                onClick={() => setShowAddSourceModal(false)}
                className="text-zinc-500 hover:text-zinc-300 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="space-y-3 text-xs">
              <div>
                <label className="text-zinc-400 block mb-1">Provider / Verification Scheme</label>
                <select
                  value={newSourceProvider}
                  onChange={(e) => setNewSourceProvider(e.target.value)}
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                >
                  <option value="Stripe">Stripe (Stripe-Signature HMAC-SHA256)</option>
                  <option value="Paystack">Paystack (x-paystack-signature HMAC-SHA512)</option>
                  <option value="GitHub">GitHub (X-Hub-Signature-256)</option>
                  <option value="Shopify">Shopify (X-Shopify-Hmac-Sha256)</option>
                  <option value="Resend">Resend (svix-signature HMAC-SHA256)</option>
                  <option value="Custom HMAC">Custom HMAC (X-HookStride-Signature)</option>
                </select>
              </div>
              <div>
                <label className="text-zinc-400 block mb-1">Source Display Name</label>
                <input
                  type="text"
                  required
                  value={newSourceName}
                  onChange={(e) => setNewSourceName(e.target.value)}
                  placeholder="e.g. Stripe EU Subscriptions"
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                />
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowAddSourceModal(false)}
                className="px-3 py-1.5 rounded-lg bg-zinc-900 text-xs text-zinc-400 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="px-4 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
              >
                Provision Source URL
              </button>
            </div>
          </form>
        </div>
      );
}
