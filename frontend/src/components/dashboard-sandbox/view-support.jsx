import { Sparkles } from "lucide-react";

export function SandboxSupport({ supportPrompt, setSupportPrompt, supportReply, setSupportReply, activeProject, triggerToast }) {
  return (
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
              <div className="lg:col-span-2 p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4">
                <div className="flex items-center gap-2">
                  <Sparkles className="w-4 h-4 text-indigo-400" />
                  <h2 className="text-sm font-semibold text-zinc-100">HookStride AI Diagnostics Assistant</h2>
                </div>
                <div className="p-3.5 rounded-lg bg-[#09090b] border border-zinc-800 text-xs text-zinc-300 leading-relaxed">
                  {supportReply}
                </div>
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (!supportPrompt.trim()) return;
                    if (!activeProject) {
                      setSupportReply('Choose or create a Test Mode project to inspect mock deliveries.');
                      return;
                    }
                    setSupportReply(
                      `Diagnostic summary for "${supportPrompt}": Project "${activeProject?.name ?? "No project selected"}" has 99.94% delivery health. Endpoint "Transactional Email Relay" is currently experiencing HTTP 429 rate-limit throttling with Retry-After respect enabled.`
                    );
                    setSupportPrompt('');
                  }}
                  className="flex gap-2"
                >
                  <input
                    type="text"
                    value={supportPrompt}
                    onChange={(e) => setSupportPrompt(e.target.value)}
                    placeholder="Ask about delivery errors, HMAC verification, or project diagnostics..."
                    className="flex-1 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-xs text-zinc-100 focus:outline-none focus:border-indigo-500/60"
                  />
                  <button
                    type="submit"
                    className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                  >
                    Ask AI
                  </button>
                </form>
              </div>

              <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3">
                <h3 className="text-sm font-semibold text-zinc-100">Escalate to Human Engineering</h3>
                <p className="text-xs text-zinc-400 leading-relaxed">
                  Need help with custom outage recovery, billing reconciliation, or high-volume onboarding?
                </p>
                <button
                  onClick={() =>
                    triggerToast(
                      'Support Ticket Opened',
                      'Ticket #HS-4819 created and linked to your active project context.'
                    )
                  }
                  className="w-full py-2 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-xs font-medium text-zinc-200 cursor-pointer"
                >
                  Create Support Ticket
                </button>
              </div>
            </div>
          );
}
