import { useState } from "react";
import { DashboardSupportTicketForm } from "../dashboard-support-ticket-form";
import { Sparkles } from "lucide-react";

const attentionStatuses = new Set(["Retrying", "Failed / DLQ"]);

export function mockDiagnostics(events) {
  if (!events.length) return "No simulated delivery history exists yet. Send a test event to see results here.";
  const delivered = events.filter(event => event.status === "Delivered").length;
  const retrying = events.filter(event => event.status === "Retrying").length;
  const failed = events.filter(event => event.status === "Failed / DLQ").length;
  const newest = events.find(event => attentionStatuses.has(event.status));
  const counts = `${events.length} simulated events: ${delivered} delivered, ${retrying} retrying, and ${failed} failed.`;
  if (!newest) return counts;
  const status = Number.isInteger(newest.httpCode) ? ` · HTTP ${newest.httpCode}` : "";
  return `${counts} Latest issue: ${newest.eventType} to ${newest.destinationName} (${newest.status}${status}).`;
}

export function SandboxSupport({
  supportPrompt, setSupportPrompt, supportReply, setSupportReply, activeProject,
  events = [], tickets = [], onCreateTicket, triggerToast, autoReplayEnabledCount = 0, destinationCount = 0,
}) {
  const [draftProject, setDraftProject] = useState(undefined);
  const [confirmation, setConfirmation] = useState(null);
  const projectId = activeProject?.id ?? null;
  const scopedTickets = tickets.filter(ticket => ticket.projectId === projectId);
  // Never present an earlier project's cached result in another project.
  const reply = typeof supportReply === "object" && supportReply?.projectId === projectId
    ? supportReply.text
    : "Ask for a summary of simulated delivery results for the selected project. No message is sent to an AI service.";

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
      <section className="space-y-4 rounded-xl border border-zinc-800/90 bg-[#111113] p-5 lg:col-span-2">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-indigo-400" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-zinc-100">Simulated diagnostics</h2>
        </div>
        <p className="rounded-lg border border-zinc-800 bg-[#09090b] p-3.5 text-xs leading-relaxed text-zinc-300" role="status">
          {reply}
        </p>
        <form onSubmit={(event) => {
          event.preventDefault();
          if (!supportPrompt.trim()) return;
          setSupportReply({
            projectId,
            text: activeProject
              ? mockDiagnostics(events) + ` Auto-replay is active for ${autoReplayEnabledCount}/${destinationCount} mock destinations.`
              : "Choose or create a Test Mode project to inspect mock deliveries.",
          });
        }} className="flex flex-wrap gap-2">
          <label className="sr-only" htmlFor="sandbox-support-question">Diagnostic question</label>
          <input id="sandbox-support-question" type="text" value={supportPrompt} maxLength={500}
            onChange={event => setSupportPrompt(event.target.value)}
            placeholder="Ask about simulated deliveries"
            className="min-w-0 flex-1 rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-xs text-zinc-100" />
          <button type="submit" className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-500">
            Inspect mock deliveries
          </button>
        </form>
      </section>

      <section className="space-y-3 rounded-xl border border-zinc-800/90 bg-[#111113] p-5">
        <h2 className="text-sm font-semibold text-zinc-100">Test support tickets</h2>
        <p className="text-xs leading-relaxed text-zinc-400">
          Create a simulated ticket. It stays in this sandbox and does not contact support.
        </p>
        {draftProject !== projectId ? <button type="button" disabled={!onCreateTicket} onClick={() => {
          setConfirmation(null);
          setDraftProject(projectId);
        }} className="w-full rounded-lg border border-zinc-700 bg-zinc-900 py-2 text-xs font-medium text-zinc-200 hover:bg-zinc-800 disabled:opacity-50">
          Create Test Support Ticket
        </button> : <DashboardSupportTicketForm key={projectId ?? "workspace"} submitLabel="Create simulated ticket"
          unavailable={!onCreateTicket} onCancel={() => setDraftProject(undefined)} onSubmit={({ subject, description }) => {
            const ticket = {
              id: `TEST-${crypto.randomUUID()}`, projectId, subject, description,
              createdAt: new Date().toISOString(), status: "Open",
            };
            onCreateTicket(ticket);
            setDraftProject(undefined);
            setConfirmation({ projectId, reference: ticket.id });
            triggerToast("Test ticket created", "No request was sent to support.");
          }} />}
        {confirmation?.projectId === projectId && <p role="status" className="break-words text-xs text-zinc-300">
          Simulated ticket created. Reference: <strong>{confirmation.reference}</strong>. No request was sent to support.
        </p>}
        {scopedTickets.length ? (
          <ul className="divide-y divide-zinc-800" aria-label="Simulated support tickets">
            {scopedTickets.map(ticket => (
              <li key={ticket.id} className="break-words py-2 text-xs text-zinc-300">
                <p>{ticket.subject}</p>
                <p className="font-mono text-[11px] text-zinc-400">
                  {ticket.id.slice(0, 13)} · {ticket.status}
                </p>
              </li>
            ))}
          </ul>
        ) : <p className="text-xs text-zinc-400">No simulated tickets yet.</p>}
      </section>
    </div>
  );
}
