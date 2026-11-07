"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { usePathname } from "next/navigation";
import Link from "next/link";
import toast from "react-hot-toast";
import { ArrowUp, Check, HelpCircle, MessageCircle, Plus, X } from "lucide-react";
import { SupportMarkdown, safeSupportHref } from "@/components/support-markdown";
import { SupportDestinationSetup } from "@/components/support-destination-setup";
import { SupportProjectActions } from "@/components/support-project-actions";
import { SupportProjectPicker } from "@/components/support-project-picker";

type Reference = { title: string; url: string };
type SupportAction = "destination" | "destination_edit" |
  "project_actions" | "ticket" | "refund_ticket" | "select_project";

function isSupportAction(value: unknown): value is SupportAction {
  return value === "destination" || value === "destination_edit" ||
    value === "project_actions" ||
    value === "ticket" || value === "refund_ticket" || value === "select_project";
}
type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  references?: Reference[];
  feedback?: number | null;
  action?: SupportAction;
};

const NUDGE_KEY = "hookstride:support:nudge-dismissed";

const CATEGORIES = [
  ["technical", "Technical issue"],
  ["billing", "Billing discrepancy"],
  ["refund", "Refund request"],
  ["dispute", "Payment dispute"],
  ["security", "Security incident"],
  ["account", "Account recovery"],
  ["other", "Other"],
] as const;

function parseEvent(raw: string): { event: string; data: Record<string, unknown> } | null {
  const lines = raw.split("\n");
  const name = lines.find((line) => line.startsWith("event:"))?.slice(6).trim();
  const payload = lines.find((line) => line.startsWith("data:"))?.slice(5).trim();
  if (!name || !payload) return null;
  try {
    const data = JSON.parse(payload) as unknown;
    if (data && typeof data === "object" && !Array.isArray(data)) {
      return { event: name, data: data as Record<string, unknown> };
    }
  } catch {
    // Ignore malformed frames.
  }
  return null;
}

export function SupportWidget() {
  const pathname = usePathname();
  const projectOnPage = pathname?.match(/^\/dashboard\/projects\/([a-f0-9-]{36})(?:\/|$)/i)?.[1];
  const [linkedProject, setLinkedProject] = useState<string | undefined>();
  // A project-scoped documentation link can keep Support in context. This
  // client-side value never grants permission: the API revalidates membership.
  useEffect(() => {
    const candidate = new URLSearchParams(window.location.search).get("support_project_id");
    setLinkedProject(
      candidate && /^[a-f0-9-]{36}$/i.test(candidate) ? candidate : undefined,
    );
  }, [pathname]);
  const [selectedProject, setSelectedProject] = useState<string | undefined>();
  const projectId = projectOnPage || linkedProject || selectedProject;
  const scope = projectId || "public";
  const [open, setOpen] = useState(false);
  const [showNudge, setShowNudge] = useState(false);
  const [showTicket, setShowTicket] = useState(false);
  const [showDestination, setShowDestination] = useState(false);
  const [showActions, setShowActions] = useState(false);
  const [projectAction, setProjectAction] = useState<"destination.update" | undefined>();
  const [suggestNetFromCom, setSuggestNetFromCom] = useState(false);
  const [showProjectPicker, setShowProjectPicker] = useState(false);
  const [actionOpening, setActionOpening] = useState(false);
  const [messages, setMessages] = useState<Message[]>([]);
  const [conversation, setConversation] = useState("");
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [ticketBusy, setTicketBusy] = useState(false);
  const [ticketReference, setTicketReference] = useState("");
  const [category, setCategory] = useState<(typeof CATEGORIES)[number][0]>("technical");
  const [refundRecords, setRefundRecords] = useState<Array<{
    reference: string; status: string; amount_minor: number; currency: string;
  }>>([]);
  const [refundLoading, setRefundLoading] = useState(false);
  const [refundError, setRefundError] = useState("");
  useEffect(() => {
    // A single, project-scoped billing history read only when a refund form
    // is opened. The backend uses saved billing records, not Paystack polling.
    if (!showTicket || category !== "refund" || !projectId) {
      setRefundRecords([]);
      setRefundError("");
      setRefundLoading(false);
      return;
    }
    const controller = new AbortController();
    setRefundLoading(true);
    setRefundRecords([]);
    setRefundError("");
    fetch("/api/support/refund-payments?project_id=" + encodeURIComponent(projectId), {
      cache: "no-store", signal: controller.signal,
    }).then(async response => {
      if (!response.ok) throw new Error(
        response.status === 403 || response.status === 404
          ? "Only the workspace owner can review refund payments."
          : "Could not load the project's payment history.",
      );
      return response.json() as Promise<{
        records?: Array<{ reference: string; status: string;
          amount_minor: number; currency: string }>;
        refunds?: Array<{ payment_reference: string; status: string }>;
      }>;
    }).then(result => {
      const inRefund = new Set(
        (result.refunds ?? [])
          .filter(item => ["pending", "processing", "needs-attention", "processed"]
            .includes(item.status))
          .map(item => item.payment_reference),
      );
      setRefundRecords((result.records ?? []).filter(
        item => item.status === "succeeded" && !inRefund.has(item.reference),
      ));
    }).catch(error => {
      if (!controller.signal.aborted) setRefundError(
        error instanceof Error ? error.message : "Could not load payments.",
      );
    }).finally(() => {
      if (!controller.signal.aborted) setRefundLoading(false);
    });
    return () => controller.abort();
  }, [showTicket, category, projectId]);

  const bottom = useRef<HTMLDivElement | null>(null);
  const historyRequestVersion = useRef(0);

  useEffect(() => {
    let cancelled = false;
    const requestVersion = ++historyRequestVersion.current;
    const key = "hookstride:support:" + scope;
    const saved = sessionStorage.getItem(key) ?? "";
    setConversation(saved);
    setMessages([]);
    setShowTicket(false);
    setShowDestination(false);
    setShowActions(false);
    setShowProjectPicker(false);
    setTicketReference("");
    if (saved) {
      fetch("/api/support/ai?conversation=" + encodeURIComponent(saved), { cache: "no-store" })
        .then(async (response) => {
          if (!response.ok) throw new Error("expired");
          return response.json() as Promise<{ messages?: Message[] }>;
        })
        .then((data) => {
          if (!cancelled && historyRequestVersion.current === requestVersion) {
            setMessages(Array.isArray(data.messages) ? data.messages : []);
          }
        })
        .catch(() => {
          if (!cancelled && historyRequestVersion.current === requestVersion) {
            sessionStorage.removeItem(key);
            setConversation("");
            setMessages([]);
          }
        });
    }
    return () => { cancelled = true; };
  }, [scope]);

  useEffect(() => {
    if (open || messages.length > 0 || sessionStorage.getItem(NUDGE_KEY)) return;
    const timer = window.setTimeout(() => {
      if (document.visibilityState === "visible") setShowNudge(true);
    }, 15000);
    return () => window.clearTimeout(timer);
  }, [open, messages.length]);

  function dismissNudge() {
    sessionStorage.setItem(NUDGE_KEY, "1");
    setShowNudge(false);
  }

  async function openProjectActions(
    initialAction?: "destination.update",
    suggestion = false,
  ) {
    if (!projectId || busy || ticketBusy || actionOpening) return;
    setActionOpening(true);
    try {
      const response = await fetch(
        "/api/support/project-actions?project_id=" + encodeURIComponent(projectId),
        { cache: "no-store" },
      );
      if (!response.ok) {
        const body = await response.json().catch(() => ({})) as { detail?: string };
        throw new Error(
          response.status === 404
            ? "Project assistance isn't available on this environment yet."
            : body.detail || "Project assistance is unavailable.",
        );
      }
      setShowTicket(false);
      setShowDestination(false);
      setProjectAction(initialAction);
      setSuggestNetFromCom(suggestion);
      setShowActions(true);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Project assistance is unavailable.");
    } finally {
      setActionOpening(false);
    }
  }

  function openSupport() {
    dismissNudge();
    setOpen(true);
  }

  function openHumanTicket(requestCategory?: "refund") {
    if (requestCategory) setCategory(requestCategory);
    setTicketReference("");
    setShowProjectPicker(false);
    setShowActions(false);
    setShowDestination(false);
    setShowTicket(true);
  }

  function openDestinationForm() {
    if (!projectId || busy || ticketBusy) return;
    setShowTicket(false);
    setShowProjectPicker(false);
    setShowActions(false);
    setShowDestination(true);
  }

  function openSuggestedAction(action: SupportAction, requestText = "") {
    if (action === "select_project") setShowProjectPicker(true);
    if (action === "ticket") openHumanTicket();
    if (action === "refund_ticket") openHumanTicket("refund");
    if (action === "destination") openDestinationForm();
    if (action === "project_actions") void openProjectActions();
    if (action === "destination_edit") {
      const suggestsNet = /\.net\b/i.test(requestText) &&
        /\.com\b/i.test(requestText) &&
        /\b(?:instead|insted|replace|change|switch|use)\b/i.test(requestText);
      void openProjectActions("destination.update", suggestsNet);
    }
  }

  function startNewChat() {
    if (busy || ticketBusy) return;
    // Invalidate any pending history response, so a previous conversation
    // cannot reappear after the user deliberately starts a new chat.
    historyRequestVersion.current++;
    sessionStorage.removeItem("hookstride:support:" + scope);
    setConversation("");
    setMessages([]);
    setQuestion("");
    setShowTicket(false);
    setShowDestination(false);
    setShowActions(false);
    setShowProjectPicker(false);
    setTicketReference("");
    setCategory("technical");
  }

  useEffect(() => {
    if (open) bottom.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [messages, open]);

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const message = question.trim();
    if (busy || message.length < 2 || message.length > 1200) return;
    const id = "pending-" + Date.now();
    setBusy(true);
    setQuestion("");
    setMessages((previous) => [
      ...previous,
      { id: "user-" + id, role: "user", content: message },
      { id, role: "assistant", content: "" },
    ]);
    try {
      const response = await fetch("/api/support/ai", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message,
          ...(conversation ? { conversation } : {}),
          ...(projectId ? { project_id: projectId } : {}),
        }),
      });
      if (!response.ok || !response.body) {
        const problem = await response.json().catch(() => ({})) as { detail?: string };
        throw new Error(problem.detail || "Support could not answer.");
      }
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let finished = false;
      while (true) {
        const read = await reader.read();
        if (read.done) break;
        buffer += decoder.decode(read.value, { stream: true }).replace(/\r\n/g, "\n");
        const frames = buffer.split("\n\n");
        buffer = frames.pop() ?? "";
        for (const frame of frames) {
          const parsed = parseEvent(frame);
          if (!parsed) continue;
          const { event: name, data } = parsed;
          if (name === "start") {
            if (typeof data.conversation === "string") {
              setConversation(data.conversation);
              sessionStorage.setItem("hookstride:support:" + scope, data.conversation);
            }
            if (Array.isArray(data.references)) {
              const refs = data.references.filter(
                (ref): ref is Reference =>
                  Boolean(ref) && typeof ref === "object" &&
                  typeof ref.title === "string" &&
                  typeof ref.url === "string" && safeSupportHref(ref.url) !== null,
              );
              setMessages((previous) =>
                previous.map((item) => item.id === id ? { ...item, references: refs } : item),
              );
            }
          } else if (name === "action" && isSupportAction(data.kind)) {
            const action = data.kind;
            setMessages((previous) =>
              previous.map((item) => item.id === id ? { ...item, action } : item),
            );
          } else if (name === "delta" && typeof data.text === "string") {
            setMessages((previous) =>
              previous.map((item) =>
                item.id === id ? { ...item, content: item.content + data.text } : item,
              ),
            );
          } else if (name === "done" && typeof data.id === "string") {
            setMessages((previous) =>
              previous.map((item) => item.id === id ? { ...item, id: data.id as string } : item),
            );
            finished = true;
          } else if (name === "error") {
            throw new Error(typeof data.detail === "string" ? data.detail : "Support could not answer.");
          }
        }
      }
      if (!finished) throw new Error("The connection was interrupted. Please retry.");
    } catch (error) {
      const detail = error instanceof Error ? error.message : "Support could not answer.";
      setMessages((previous) =>
        previous.map((item) =>
          item.id === id ? { ...item, content: item.content || detail } : item,
        ),
      );
      toast.error(detail);
    } finally {
      setBusy(false);
    }
  }

  async function feedback(messageId: string, helpful: boolean) {
    if (!conversation) return;
    try {
      const response = await fetch("/api/support/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ conversation, message_id: messageId, helpful }),
      });
      if (!response.ok) throw new Error("Could not save feedback");
      setMessages((previous) =>
        previous.map((message) =>
          message.id === messageId ? { ...message, feedback: helpful ? 1 : -1 } : message,
        ),
      );
      toast.success("Feedback received");
    } catch {
      toast.error("Could not save feedback");
    }
  }

  async function createTicket(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (ticketBusy) return;
    if (category === "refund" && (!projectId || refundLoading || refundError
      || refundRecords.length === 0)) {
      toast.error("Select a project and confirmed successful payment first.");
      return;
    }
    setTicketBusy(true);
    const form = event.currentTarget;
    const fields = Object.fromEntries(new FormData(form));
    // Authenticated members use their verified email when this field is blank.
    const replyEmail = String(fields.email || "").trim();
    if (replyEmail) fields.email = replyEmail;
    else delete fields.email;
    try {
      const response = await fetch("/api/support/tickets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...fields,
          category,
          ...(conversation ? { conversation } : {}),
          ...(projectId ? { project_id: projectId } : {}),
        }),
      });
      const data = await response.json() as {
        detail?: string; reference?: string;
        payment_reference?: string[]; project_id?: string[];
        refund_reason?: string[];
      };
      if (!response.ok || !data.reference) {
        throw new Error(
          data.detail || data.payment_reference?.[0] ||
          data.project_id?.[0] || data.refund_reason?.[0] ||
          "Could not create the ticket.",
        );
      }
      setTicketReference(data.reference);
      toast.success("Support ticket created");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Could not create the ticket.");
    } finally {
      setTicketBusy(false);
    }
  }

  return (
    <div className="hs-support" data-scope={scope}>
      {!open && showNudge && (
        <div className="hs-support-nudge" role="status" aria-label="Support suggestion">
          <button type="button" className="hs-support-nudge-dismiss"
            aria-label="Dismiss support suggestion" onClick={dismissNudge}>
            <X size={15} />
          </button>
          <p>Do you need help?</p>
          <button type="button" className="hs-support-nudge-action" onClick={openSupport}>
            Chat with support →
          </button>
        </div>
      )}
      {open && (
        <section className="hs-support-panel" role="dialog" aria-label="Hookstride Support">
          <header className="hs-support-header">
            <div>
              <strong>Hookstride Support</strong>
              <span>Answers and human support</span>
            </div>
            <div className="hs-support-header-actions">
              {!showTicket && !showDestination && !showActions && (conversation || messages.length > 0) && (
                <button type="button" className="hs-support-new-chat"
                  onClick={startNewChat} disabled={busy || ticketBusy}
                  aria-label="New chat" title="Start a new conversation">
                  <Plus size={15} aria-hidden="true" />
                  <span>New chat</span>
                </button>
              )}
              <button type="button" onClick={() => setOpen(false)} aria-label="Close support">
                <X size={18} />
              </button>
            </div>
          </header>
          {showProjectPicker ? (
            <SupportProjectPicker
              onBack={() => setShowProjectPicker(false)}
              onSelect={(id) => {
                setSelectedProject(id);
                setShowProjectPicker(false);
                setConversation("");
                setMessages([]);
                setQuestion("");
              }}
            />
          ) : showActions && projectId ? (
            <SupportProjectActions projectId={projectId}
              initialAction={projectAction} suggestNetFromCom={suggestNetFromCom}
              onBack={() => setShowActions(false)} />
          ) : showDestination && projectId ? (
            <SupportDestinationSetup projectId={projectId}
              onBack={() => setShowDestination(false)} />
          ) : showTicket ? (
            <div className="hs-support-ticket-view">
              <button type="button" className="hs-support-back" onClick={() => setShowTicket(false)}>
                ← Back to conversation
              </button>
              {ticketReference ? (
                <div className="hs-support-confirmation" role="status">
                  <Check size={24} />
                  <h3>Request received</h3>
                  <p>Reference: <strong>{ticketReference}</strong></p>
                  <p>We&apos;ll review it and respond by email.</p>
                </div>
              ) : (
                <form className="hs-support-ticket-form" onSubmit={createTicket}>
                  <h3>Contact a person</h3>
                  <p>Describe the issue without including credentials, recovery codes or event payloads.</p>
                  {conversation && <p>Your existing support conversation will be linked to this ticket.</p>}
                  <label>Category
                    <select name="category" value={category} onChange={(e) => setCategory(e.target.value as typeof category)}>
                      {CATEGORIES.map(([value, label]) =>
                        <option key={value} value={value}>{label}</option>)}
                    </select>
                  </label>
                  {category === "refund" && (
                    <div className="hs-support-refund-intake">
                      <p>
                        Refund requests follow the{" "}
                        <Link href="/billing-policy" target="_blank" rel="noopener noreferrer">
                          Billing and Refund Policy
                        </Link>. Unused purchases are normally reviewed within
                        14 calendar days of confirmed payment. Partial use,
                        older purchases, disputed charges and legal rights
                        require individual review; submitting does not issue a refund.
                      </p>
                      {!projectId ? (
                        <p>Open the project that made the payment in your
                          dashboard before requesting a refund.</p>
                      ) : (
                        <>
                          <p>Payment history is checked in this project only.
                            Failed, abandoned, and pending payments are not
                            eligible refund payments. If money was debited,
                            choose Billing discrepancy instead.</p>
                          {refundError && <p role="alert">{refundError}</p>}
                          {refundLoading ? <p>Checking recorded payments…</p> :
                            !refundError && !refundRecords.length
                              ? <p>No confirmed successful payments are available
                                for a new refund request in this project.</p> : null}
                          <label>Confirmed payment
                            <select name="payment_reference" required
                              disabled={refundLoading || !!refundError || !refundRecords.length}
                              defaultValue="">
                              <option value="">Choose successful payment</option>
                              {refundRecords.map(record => (
                                <option key={record.reference} value={record.reference}>
                                  {record.reference} — {record.currency}{" "}
                                  {(record.amount_minor / 100).toFixed(2)}
                                </option>
                              ))}
                            </select>
                          </label>
                          <label>Refund reason
                            <select name="refund_reason" required defaultValue="unused">
                              <option value="unused">Unused prepaid purchase</option>
                              <option value="duplicate">Duplicate charge</option>
                              <option value="incorrect">Incorrect charge</option>
                              <option value="service">Service-related issue</option>
                              <option value="legal">Legal entitlement</option>
                              <option value="other">Other reason</option>
                            </select>
                          </label>
                          <p>
                            <Link href={`/dashboard/projects/${projectId}/billing`}>
                              View project payment history
                            </Link>
                          </p>
                        </>
                      )}
                    </div>
                  )}
                  <label>Subject
                    <input name="subject" minLength={5} maxLength={160} required
                      defaultValue="Follow-up to my support conversation"
                      placeholder="What can we help with?" />
                  </label>
                  <label>Reply email (required for visitors)
                    <input name="email" type="email" maxLength={254} placeholder="you@example.com" />
                  </label>
                  <label>Details
                    <textarea name="description" minLength={15} maxLength={4000} rows={5}
                      required defaultValue="Please review the linked support conversation. I would like help resolving the issue discussed there."
                      placeholder="Tell us what happened." />
                  </label>
                  <button type="submit" className="hs-support-primary" disabled={ticketBusy || (category === "refund" && (
                      !projectId || refundLoading || !!refundError || !refundRecords.length
                    ))}>
                    {ticketBusy ? "Submitting…" : "Create ticket"}
                  </button>
                </form>
              )}
            </div>
          ) : (
            <>
              <div className="hs-support-messages" aria-live="polite">
                {messages.length === 0 && (
                  <div className="hs-support-empty">
                    <HelpCircle size={24} aria-hidden="true" />
                    <h3>How can we help?</h3>
                    <p>Ask about incoming webhooks, destinations, delivery failures, integrations or billing.</p>
                    <p className="hs-support-private-note">Never share API keys, signing secrets or recovery codes.</p>
                  </div>
                )}
                {messages.map((message, index) => (
                  <div key={message.id} className={"hs-support-message hs-support-" + message.role}>
                    <span>{message.role === "assistant" ? "Support" : "You"}</span>
                    {message.role === "assistant" ? (
                      <div className="hs-support-bubble">
                        <SupportMarkdown content={message.content || (busy ? "Thinking…" : "")} />
                      </div>
                    ) : (
                      <p>{message.content}</p>
                    )}
                    {message.role === "assistant" && message.action && (
                      <div className="hs-support-quick-actions">
                        <button type="button" className="hs-support-primary"
                          onClick={() => openSuggestedAction(
                            message.action!,
                            messages.slice(0, index).reverse()
                              .find(item => item.role === "user")?.content || "",
                          )}
                          disabled={busy || ticketBusy || actionOpening}>
                          {message.action === "destination" ? "Review destination setup →"
                            : message.action === "destination_edit" ? "Edit receiving endpoint →"
                            : message.action === "project_actions" ? "Open project assistance →"
                            : message.action === "select_project" ? "Choose a project →"
                            : message.action === "refund_ticket" ? "Review refund request →"
                            : "Contact a person →"}
                        </button>
                      </div>
                    )}
                    {message.role === "assistant" && Boolean(message.references?.length) && (
                      <div className="hs-support-references">
                        <small>Related documentation</small>
                        {message.references?.map((reference, index) => {
                          const href = safeSupportHref(reference.url);
                          return href ? (
                            <a key={reference.url + index} href={href} rel="noopener noreferrer">
                              {reference.title}
                            </a>
                          ) : null;
                        })}
                      </div>
                    )}
                    {message.role === "assistant" && !message.id.startsWith("pending-") && conversation && (
                      <div className="hs-support-feedback">
                        <span>Helpful?</span>
                        <button type="button" aria-label="Helpful answer"
                          aria-pressed={message.feedback === 1} onClick={() => feedback(message.id, true)}>
                          Yes
                        </button>
                        <button type="button" aria-label="Unhelpful answer"
                          aria-pressed={message.feedback === -1} onClick={() => feedback(message.id, false)}>
                          No
                        </button>
                      </div>
                    )}
                  </div>
                ))}
                <div ref={bottom} />
              </div>
              <form className="hs-support-composer" onSubmit={send}>
                <label htmlFor="hs-support-question" className="hs-support-sr-only">Your support question</label>
                <textarea id="hs-support-question" value={question} rows={2} maxLength={1200}
                  placeholder="Ask a question…" onChange={(e) => setQuestion(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      e.currentTarget.form?.requestSubmit();
                    }
                  }}
                />
                <button type="submit" disabled={busy || question.trim().length < 2}
                  aria-label="Send question">
                  <ArrowUp size={19} />
                </button>
              </form>
              <div className="hs-support-quick-actions">
                {!projectId && (
                  <button type="button" onClick={() => setShowProjectPicker(true)}>
                    Choose a project
                  </button>
                )}
                {projectId && (
                  <button type="button" disabled={actionOpening}
                    onClick={() => void openProjectActions()}>
                    {actionOpening ? "Checking project assistance…" :
                      "Manage connections and diagnose deliveries"}
                  </button>
                )}
                {projectId && (
                  <button type="button" onClick={openDestinationForm}>
                    + Add destination
                  </button>
                )}
                <button type="button" className="hs-support-escalate"
                  onClick={() => openHumanTicket()}>
                  Need a person? Create a support ticket →
                </button>
              </div>
            </>
          )}
        </section>
      )}
      <button type="button" className="hs-support-toggle" aria-label="Open Hookstride Support"
        aria-expanded={open} onClick={() => {
          if (open) setOpen(false);
          else openSupport();
        }}>
        {open ? <X size={19} /> : <MessageCircle size={19} />}
        <span>{open ? "Close" : "Support"}</span>
      </button>
    </div>
  );
}
