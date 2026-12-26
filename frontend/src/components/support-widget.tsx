"use client";

import { FormEvent, useCallback, useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import toast from "react-hot-toast";
import {
  Check,
  History,
  MessageSquare,
  ShieldAlert,
  Plus,
  Trash2,
  X,
} from "lucide-react";
import {
  SupportMarkdown,
  safeSupportHref,
} from "@/components/support-markdown";
import { SupportProjectPicker } from "@/components/support-project-picker";
import { HumanSupportThread } from "@/components/human-support-thread";
import { isPublicAccountId } from "@/lib/account-profile";
import { accountSupportHeader, accountSupportValue, clearAccountHandoff, readAccountHandoff, rememberAccountHandoff } from "@/lib/dashboard-support-scope";
import { HUMAN_HANDOFF_MESSAGE, confirmsHumanHandoff, declinesOrDescribesHandoff, explicitHumanRequest, extractHandoffContext, formatHandoffContext, handoffHref, handoffTicketId, handoffTopic, parseQueuedHandoff, stageSupportHandoff, readPublicHandoff, rememberPublicHandoff, clearPublicHandoff, type HandoffContext, type HandoffTopic, type QueuedHandoff } from "@/lib/support-handoff";

type Handoff = { scope: string; topic: HandoffTopic; context: HandoffContext };
type AutoHandoff = ({ scope: string; requestId: string; stage: "queuing" | "verify" | "retry" | "unavailable" } |
  { scope: string; requestId: string; stage: "queued"; receipt: QueuedHandoff }) & { offer?: Handoff };


type Reference = { title: string; url: string };
type HistoryItem = { conversation: string; title: string; updated_at: string };
type SupportAction = "ticket" | "select_project";

function isSupportAction(value: unknown): value is SupportAction {
  return value === "ticket" || value === "select_project";
}
type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  references?: Reference[];
  feedback?: number | null;
  action?: SupportAction;
};

const QUICK_PROMPTS = [
  "Understand credit exhaustion",
  "Verify HMAC-SHA256 signature",
  "Replay DLQ event safely",
] as const;

function parseEvent(
  raw: string,
): { event: string; data: Record<string, unknown> } | null {
  const lines = raw.split("\n");
  const name = lines
    .find((line) => line.startsWith("event:"))
    ?.slice(6)
    .trim();
  const payload = lines
    .find((line) => line.startsWith("data:"))
    ?.slice(5)
    .trim();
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
  return pathname === "/dashboard" || pathname?.startsWith("/dashboard/") || pathname === "/dashboard-test" || pathname?.startsWith("/dashboard-test/")
    ? null
    : <LiveSupportWidget />;
}

export function DashboardSupportWidget({ accountId }: { accountId: string | null }) {
  if (!isPublicAccountId(accountId)) return null;
  return <LiveSupportWidget key={accountId} dashboardAccountId={accountId} />;
}

function LiveSupportWidget({ dashboardAccountId }: { dashboardAccountId?: string } = {}) {
  const accountOnly = dashboardAccountId !== undefined;
  const requestSupport = useCallback((path: string, options?: RequestInit) => {
    if (!accountOnly) return fetch(path, options);
    const headers = new Headers(options?.headers);
    headers.set(accountSupportHeader, accountSupportValue);
    return fetch(path, { ...options, headers });
  }, [accountOnly]);
  const pathname = usePathname();
  const projectOnPage = accountOnly ? undefined : pathname?.match(
    /^\/dashboard\/projects\/([a-f0-9-]{36})(?:\/|$)/i,
  )?.[1];
  const [linkedProject, setLinkedProject] = useState<string | undefined>();
  // A project-scoped documentation link can keep Support in context. This
  // client-side value never grants permission: the API revalidates membership.
  useEffect(() => {
    if (accountOnly) return;
    const candidate = new URLSearchParams(window.location.search).get(
      "support_project_id",
    );
    // eslint-disable-next-line react-hooks/set-state-in-effect -- Read browser URL state after hydration.
    setLinkedProject(
      candidate && /^[a-f0-9-]{36}$/i.test(candidate) ? candidate : undefined,
    );
  }, [pathname, accountOnly]);
  const [selectedProject, setSelectedProject] = useState<string | undefined>();
  const savedProjectVersionRef = useRef(0);
  // Do not start a public conversation while validating a saved project.
  const [savedProjectStatus, setSavedProjectStatus] = useState<
    "loading" | "ready" | "error"
  >(accountOnly ? "ready" : "loading");
  useEffect(() => {
    if (accountOnly) return;
    const key = "hookstride:support:selected-project";
    const saved = sessionStorage.getItem(key);
    const restoreVersion = savedProjectVersionRef.current;
    if (!saved || !/^[a-f0-9-]{36}$/i.test(saved)) {
      if (saved) sessionStorage.removeItem(key);
      // eslint-disable-next-line react-hooks/set-state-in-effect -- Complete browser session restoration.
      setSavedProjectStatus("ready");
      return;
    }
    const controller = new AbortController();
    fetch("/api/support/projects", {
      cache: "no-store",
      signal: controller.signal,
    })
      .then(async (response) => {
        if (
          controller.signal.aborted ||
          savedProjectVersionRef.current !== restoreVersion
        )
          return;
        if (response.status === 401 || response.status === 403) {
          sessionStorage.removeItem(key);
          setSavedProjectStatus("ready");
          return;
        }
        if (!response.ok) {
          setSavedProjectStatus("error");
          return;
        }
        const data = (await response.json()) as {
          projects?: Array<{ id: string; is_active: boolean }>;
        };
        if (
          controller.signal.aborted ||
          savedProjectVersionRef.current !== restoreVersion
        )
          return;
        if (data.projects?.some((p) => p.id === saved && p.is_active)) {
          setSelectedProject(saved);
        } else {
          sessionStorage.removeItem(key);
        }
        setSavedProjectStatus("ready");
      })
      .catch(() => {
        if (
          !controller.signal.aborted &&
          savedProjectVersionRef.current === restoreVersion
        ) {
          setSavedProjectStatus("error");
        }
      });
    return () => controller.abort();
  }, [accountOnly]);
  const projectId = accountOnly ? undefined : projectOnPage || linkedProject || selectedProject;
  const scope = accountOnly ? "account:" + dashboardAccountId : projectId || "public";
  const [open, setOpen] = useState(false);
  const [hasOpened, setHasOpened] = useState(false);
  const [showTicket, setShowTicket] = useState(false);
  const ticketTitleRef = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (showTicket) ticketTitleRef.current?.focus();
  }, [showTicket]);
  const [ticketError, setTicketError] = useState("");
  const [handoff, setHandoff] = useState<Handoff | null>(null);
  const [conversationLimit, setConversationLimit] = useState(false);
  const contextualHandoff = handoff?.scope === scope ? handoff : null;
  const [autoHandoff, setAutoHandoff] = useState<AutoHandoff | null>(null);
  const activeAutoHandoff = autoHandoff?.scope === scope ? autoHandoff : null;
  const [handoffStorageError, setHandoffStorageError] = useState(false);
  const handoffFlight = useRef<string | null>(null);
  const handoffRequest = useRef<{ id: string; scope: string; conversation?: string; projectId?: string; topic?: HandoffTopic; eventId?: string } | null>(null);
  const activeTicketState = activeAutoHandoff?.stage === "queued" &&
    (activeAutoHandoff.receipt.status === "open" || activeAutoHandoff.receipt.status === "in_progress");
  const [ticketDraft, setTicketDraft] = useState("");
  const [ticketContext, setTicketContext] = useState<{ conversation: string; projectId?: string } | null>(null);
  const [inboxProbeComplete, setInboxProbeComplete] = useState(false);
  const [linkedHumanTicket, setHumanTicket] = useState<string | null>(null);
  // A valid authenticated unread response doubles as a compatibility probe.
  // Older backends can still accept regular support tickets, but have no inbox.
  const [unreadCount, setUnreadCount] = useState<number | null>(null);
  const [acceptsInboxTickets, setAcceptsInboxTickets] = useState(false);
  const humanSupportAvailable = unreadCount !== null;
  const humanTicket = humanSupportAvailable ? linkedHumanTicket : null;
  const unreadSupport = unreadCount ?? 0;
  const dashboardPage = Boolean(pathname?.startsWith("/dashboard"));
  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let controller: AbortController | undefined;
    const refresh = async () => {
      if (cancelled) return;
      if (((dashboardPage && !accountOnly) || open) && !document.hidden) {
        controller = new AbortController();
        try {
          const response = await fetch("/api/support/human?unread=1", {
            cache: "no-store",
            signal: controller.signal,
          });
          if (response.ok) {
            const data = (await response.json().catch(() => null)) as {
              unread_count?: unknown;
              inbox_version?: unknown;
              accepts_inbox_tickets?: unknown;
            } | null;
            const count = data?.unread_count;
            if (!cancelled) {
              // The older signed account endpoint returns only unread_count.
              // Its authenticated tickets endpoint saves signed tickets in-app.
              // An explicit version/capability response is never treated as legacy.
              const legacyAccountInbox = accountOnly && data !== null &&
                !Object.hasOwn(data, "inbox_version") && !Object.hasOwn(data, "accepts_inbox_tickets");
              const modernInbox = data?.inbox_version === 1 && typeof data.accepts_inbox_tickets === "boolean";
              const valid = (legacyAccountInbox || modernInbox) &&
                typeof count === "number" && Number.isSafeInteger(count) && count >= 0;
              setUnreadCount(valid ? count : null);
              setAcceptsInboxTickets(valid && (legacyAccountInbox || data?.accepts_inbox_tickets === true));
              if (!valid) setHumanTicket(null);
            }
          } else if (!cancelled) {
            if ([401, 403, 404, 410].includes(response.status)) {
              setAcceptsInboxTickets(false);
              // Authorization or the inbox endpoint was removed; close the thread.
              setUnreadCount(null);
              setHumanTicket(null);
              setAutoHandoff(previous => previous?.stage === "queued" ? null : previous);
            }
          }
        } catch {
          // A still-verified inbox can retry without silently changing delivery channel.
        } finally {
          if (!cancelled) setInboxProbeComplete(true);
        }
      }
      if (!cancelled) timer = setTimeout(refresh, 30000);
    };
    if ((dashboardPage && !accountOnly) || open) void refresh();
    else {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- Clear private badge outside the authenticated dashboard.
      setUnreadCount(null);
    }
    return () => { cancelled = true; controller?.abort(); clearTimeout(timer); };
  }, [accountOnly, dashboardPage, open, pathname]);
  const [showProjectPicker, setShowProjectPicker] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [historyItems, setHistoryItems] = useState<HistoryItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState("");
  const [historyDeleting, setHistoryDeleting] = useState(false);
  const [messages, setMessages] = useState<Message[]>([]);
  const [conversation, setConversation] = useState("");
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [ticketBusy, setTicketBusy] = useState(false);
  const supportSending = useRef(false);
  const [unsentHumanMessage, setUnsentHumanMessage] = useState("");
  const [ticketReference, setTicketReference] = useState("");
  const [guestTicket, setGuestTicket] = useState("");
  const bottom = useRef<HTMLDivElement | null>(null);
  const widgetRef = useRef<HTMLDivElement | null>(null);
  const supportTitleRef = useRef<HTMLHeadingElement | null>(null);
  const supportToggleRef = useRef<HTMLButtonElement | null>(null);
  const appliedScopeRef = useRef<string | null>(null);
  const pendingMessageSequence = useRef(0);
  const historyRequestVersion = useRef(0);
  const historyListVersion = useRef(0);
  const liveScope = useRef(scope);
  useLayoutEffect(() => {
    liveScope.current = scope;
  }, [scope]);

  useEffect(() => {
    if (!open) return;
    const hasOneTimeCredential = () =>
      Boolean(document.querySelector("dialog.hs-secret-dialog[open]"));
    const dismissOutside = (event: PointerEvent) => {
      if (hasOneTimeCredential()) return;
      if (
        widgetRef.current &&
        !event.composedPath().includes(widgetRef.current)
      ) {
        setOpen(false);
      }
    };
    const dismissEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.defaultPrevented && !hasOneTimeCredential()) {
        const focusWasInWidget = widgetRef.current?.contains(document.activeElement);
        setOpen(false);
        if (focusWasInWidget) requestAnimationFrame(() => supportToggleRef.current?.focus());
      }
    };
    document.addEventListener("pointerdown", dismissOutside);
    document.addEventListener("keydown", dismissEscape);
    return () => {
      document.removeEventListener("pointerdown", dismissOutside);
      document.removeEventListener("keydown", dismissEscape);
    };
  }, [open]);

  useEffect(() => {
    if (open) supportTitleRef.current?.focus({ preventScroll: true });
  }, [open]);

  useEffect(() => {
    if ((accountOnly && !hasOpened) || appliedScopeRef.current === scope) return;
    appliedScopeRef.current = scope;
    let cancelled = false;
    const requestVersion = ++historyRequestVersion.current;
    // Invalidate history-list responses from another project before resetting UI.
    historyListVersion.current++;
    setShowHistory(false);
    setHandoff(null);
    setConversationLimit(false);
    setTicketDraft("");
    setTicketContext(null);
    setShowTicket(false);
    setHistoryItems([]);
    setHistoryError("");
    setHistoryLoading(false);
    setHistoryDeleting(false);
    const key = "hookstride:support:" + scope;
    const fresh =
      sessionStorage.getItem("hookstride:support:new:" + scope) === "1";
    const saved = fresh ? "" : (sessionStorage.getItem(key) ?? "");
    // Account history only lists active handoffs. A previously verified ID
    // is a lookup hint for the scoped inbox, including after staff close it.
    const restoredTicketId = dashboardAccountId === undefined
      ? undefined : readAccountHandoff(dashboardAccountId)?.ticketId;
    setHumanTicket(restoredTicketId ?? null);
    const pending = dashboardAccountId === undefined ? readPublicHandoff(scope, projectId) : null;
    if (pending) setAutoHandoff({ scope, requestId: pending.id, stage: "retry" });
    setConversation(saved);
    setMessages([]);
    // A person-to-person request is independent of the project used for AI help.
    setShowProjectPicker(false);
    const query = new URLSearchParams();
    if (saved) query.set("conversation", saved);
    else if (projectId) query.set("project_id", projectId);
    if (fresh) return;
    requestSupport("/api/support/ai?" + query.toString(), { cache: "no-store" })
      .then(async (response) => {
        if (!response.ok) {
          const gone = [401, 403, 404].includes(response.status);
          throw new Error(gone ? "expired" : "temporary");
        }
        return response.json() as Promise<{
          messages?: Message[];
          conversation?: string;
          human_ticket_id?: string | null;
        }>;
      })
      .then((data) => {
        if (!cancelled && historyRequestVersion.current === requestVersion) {
          if (data.conversation) {
            setConversation(data.conversation);
            sessionStorage.setItem(key, data.conversation);
          }
          setMessages(Array.isArray(data.messages) ? data.messages : []);
          if (!restoredTicketId && data.human_ticket_id) setHumanTicket(data.human_ticket_id);
        }
      })
      .catch((error: unknown) => {
        if (
          !cancelled &&
          historyRequestVersion.current === requestVersion &&
          error instanceof Error &&
          error.message === "expired"
        ) {
          sessionStorage.removeItem(key);
          setConversation("");
          setMessages([]);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [scope, projectId, accountOnly, dashboardAccountId, hasOpened, requestSupport]);

  function openSupport() {
    if (accountOnly) setHasOpened(true);
    setOpen(true);
  }

  function openHumanTicket(offer: Handoff) {
    setTicketDraft(formatHandoffContext(offer.context));
    setTicketReference("");
    setGuestTicket("");
    setUnsentHumanMessage("");
    setTicketError("");
    setTicketContext(conversation && savedProjectStatus === "ready" ? { conversation, projectId } : null);
    setShowHistory(false);
    setShowProjectPicker(false);
    setShowTicket(true);
  }

  const openHumanComposer = useEffectEvent(() => {
    openSupport();
    setHandoff({ scope, topic: "other", context: {} });
  });
  useEffect(() => {
    const handle = () => openHumanComposer();
    window.addEventListener("hookstride:open-human-support", handle);
    return () => window.removeEventListener("hookstride:open-human-support", handle);
  }, []);

  function openSuggestedAction(action: SupportAction) {
    if (!accountOnly && action === "select_project" && savedProjectStatus === "ready")
      setShowProjectPicker(true);
  }

  function startNewChat() {
    if (busy || ticketBusy || historyDeleting || handoffFlight.current || activeAutoHandoff?.stage === "retry" || savedProjectStatus !== "ready")
      return;
    resetConversation();
  }

  function resetConversation() {

    // Invalidate any pending history response, so a previous conversation
    // cannot reappear after the user deliberately starts a new chat.
    historyRequestVersion.current++;
    historyListVersion.current++;
    setHistoryItems([]);
    sessionStorage.removeItem("hookstride:support:" + scope);
    sessionStorage.setItem("hookstride:support:new:" + scope, "1");
    setShowHistory(false);
    setConversation("");
    setMessages([]);
    setHandoff(null);
    setConversationLimit(false);
    // A failed response may still represent a committed ticket. Preserve the
    // same retry identity until a canonical receipt is known.
    if (activeAutoHandoff?.stage !== "retry" && !handoffFlight.current) {
      setAutoHandoff(null);
      handoffRequest.current = null;
    }
    setTicketDraft("");
    setQuestion("");
    setShowTicket(false);

    setShowProjectPicker(false);
    setTicketReference("");
    setGuestTicket("");
  }

  async function deleteHistory(item?: HistoryItem, clearAll = false) {
    if (
      busy ||
      ticketBusy ||
      historyDeleting ||

      savedProjectStatus !== "ready"
    )
      return;
    const target = item?.conversation || conversation;
    if (!clearAll && !target) return;
    if (
      !window.confirm(
        clearAll
          ? "Delete all your saved conversations in this history? This cannot be undone. Support tickets remain available."
          : "Delete this conversation? This cannot be undone. Support tickets remain available.",
      )
    )
      return;

    historyRequestVersion.current++;
    const version = ++historyListVersion.current;
    const deletionScope = scope;
    const active = conversation;
    setHistoryDeleting(true);
    setHistoryError("");
    try {
      const response = await requestSupport("/api/support/ai", {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...(clearAll ? { clear_history: true } : { conversation: target }),
          ...(projectId ? { project_id: projectId } : {}),
        }),
      });
      if (!response.ok)
        throw new Error(
          "Could not confirm deletion. Refresh history before trying again.",
        );
      if (
        liveScope.current !== deletionScope ||
        historyListVersion.current !== version
      )
        return;
      let activeDeleted = clearAll || target === active;
      // Signed conversation tokens can be refreshed. Ask the server whether the
      // active token still exists rather than comparing opaque token encodings.
      if (active && !activeDeleted) {
        try {
          const current = await requestSupport(
            "/api/support/ai?conversation=" + encodeURIComponent(active),
            { cache: "no-store" },
          );
          activeDeleted = !current.ok;
        } catch {
          // Deletion is confirmed. If the active token cannot be checked, clear
          // its local copy so already-deleted content cannot remain visible.
          activeDeleted = true;
        }
      }
      if (
        liveScope.current !== deletionScope ||
        historyListVersion.current !== version
      )
        return;
      if (activeDeleted) resetConversation();
      else
        setHistoryItems((items) =>
          items.filter((value) => value.conversation !== target),
        );
      toast.success(
        clearAll ? "Conversation history deleted." : "Conversation deleted.",
      );
    } catch (error) {
      if (
        liveScope.current === deletionScope &&
        historyListVersion.current === version
      ) {
        const message =
          error instanceof Error
            ? error.message
            : "Could not confirm deletion. Refresh history before trying again.";
        setHistoryError(message);
        toast.error(message);
      }
    } finally {
      if (liveScope.current === deletionScope) setHistoryDeleting(false);
    }
  }

  async function openHistory() {
    if (busy || ticketBusy || historyDeleting || savedProjectStatus !== "ready")
      return;

    const requestVersion = ++historyListVersion.current;
    setHandoff(null);
    setShowHistory(true);
    setHistoryLoading(true);
    setHistoryError("");
    try {
      const query = new URLSearchParams({ history: "1" });
      if (projectId) query.set("project_id", projectId);
      const response = await requestSupport("/api/support/ai?" + query.toString(), {
        cache: "no-store",
      });
      if (!response.ok) throw new Error("Could not load history.");
      const payload = (await response.json()) as {
        conversations?: HistoryItem[];
      };
      if (historyListVersion.current === requestVersion) {
        setHistoryItems(
          Array.isArray(payload.conversations) ? payload.conversations : [],
        );
      }
    } catch {
      if (historyListVersion.current === requestVersion) {
        setHistoryError("Could not load conversation history.");
      }
    } finally {
      if (historyListVersion.current === requestVersion)
        setHistoryLoading(false);
    }
  }

  async function selectHistory(item: HistoryItem) {
    setConversationLimit(false);
    if (busy || ticketBusy || historyDeleting) return;
    const requestVersion = ++historyRequestVersion.current;
    historyListVersion.current++;
    setHistoryLoading(true);
    setHistoryError("");
    try {
      const response = await requestSupport(
        "/api/support/ai?conversation=" + encodeURIComponent(item.conversation),
        { cache: "no-store" },
      );
      if (!response.ok) throw new Error("This conversation is unavailable.");
      const payload = (await response.json()) as {
        conversation?: string;
        messages?: Message[];
        human_ticket_id?: string | null;
      };
      if (historyRequestVersion.current !== requestVersion) return;
      setMessages(Array.isArray(payload.messages) ? payload.messages : []);
      if (payload.human_ticket_id) setHumanTicket(payload.human_ticket_id);
      const chosen = payload.conversation || item.conversation;
      setConversation(chosen);
      sessionStorage.setItem("hookstride:support:" + scope, chosen);
      sessionStorage.removeItem("hookstride:support:new:" + scope);
      setShowHistory(false);
      setQuestion("");
    } catch {
      if (historyRequestVersion.current === requestVersion) {
        setHistoryError("This conversation is unavailable.");
      }
    } finally {
      if (historyRequestVersion.current === requestVersion)
        setHistoryLoading(false);
    }
  }

  useEffect(() => {
    if (open && !showHistory)
      bottom.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [messages, open, showHistory]);

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await sendQuestion(question);
  }

  async function queueHumanHandoff(attemptId: string, requestScope: string, newOffer?: Handoff) {
    if (handoffFlight.current || liveScope.current !== requestScope) return;
    const offer = newOffer ?? activeAutoHandoff?.offer;
    let requestId = attemptId;
    let freshPublicAttempt = false;
    if (dashboardAccountId !== undefined) {
      const saved = readAccountHandoff(dashboardAccountId);
      const bound = saved ?? {id:attemptId, conversation:conversation || undefined, topic:offer?.topic === "other" ? undefined : offer?.topic};
      // Every replay must use the same request ID AND signed conversation.
      // Retain it even across route/mode navigation and until the ticket is closed.
      if (!saved && !rememberAccountHandoff(dashboardAccountId, bound)) {
        setHandoffStorageError(true);
        return;
      }
      setHandoffStorageError(false);
      requestId = bound.id;
      handoffRequest.current = {...bound, scope:requestScope};
    } else {
      const saved = readPublicHandoff(requestScope, projectId);
      freshPublicAttempt = saved === null;
      const eventId = projectId && offer?.context.eventId && handoffTicketId.test(offer.context.eventId)
        ? offer.context.eventId : undefined;
      const bound = saved ?? { id: requestId, conversation: conversation || undefined, projectId,
        topic: offer?.topic === "other" ? undefined : offer?.topic, eventId };
      if (!saved && !rememberPublicHandoff(requestScope, bound)) {
        setHandoffStorageError(true);
        return;
      }
      setHandoffStorageError(false);
      requestId = bound.id;
      handoffRequest.current = { ...bound, scope: requestScope };
    }
    const requestContext = handoffRequest.current;
    if (!requestContext) return;
    handoffFlight.current = requestId;
    setAutoHandoff({ scope: requestScope, requestId, stage: "queuing", offer });
    try {
      const response = await requestSupport("/api/support/ai", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: HUMAN_HANDOFF_MESSAGE, handoff_request_id: requestId,
          ...(requestContext.conversation ? { conversation: requestContext.conversation } : {}),
          ...(requestContext.projectId ? { project_id: requestContext.projectId } : {}),
          ...(requestContext.topic ? { handoff_topic: requestContext.topic } : {}),
          ...(requestContext.eventId ? { event_id: requestContext.eventId } : {}),
        }),
      });
      if (liveScope.current !== requestScope) return;
      if (response.status === 401) {
        // A fresh guest request rejected at the BFF before forwarding cannot
        // have created a ticket. Do not bind a later verified identity to its
        // guest conversation. Preserve truly uncertain earlier submissions.
        if (freshPublicAttempt &&
            response.headers.get("x-hookstride-handoff-rejected") === "authentication") {
          clearPublicHandoff(requestScope, requestContext.projectId, requestId);
        }
        setAutoHandoff({ scope: requestScope, requestId, stage: "verify", offer });
        return;
      }
      if (accountOnly && (response.status === 403 || response.status === 410)) {
        setAutoHandoff({ scope: requestScope, requestId, stage: "unavailable", offer });
        return;
      }
      if (!response.ok || !response.body) throw new Error("Queue receipt unavailable");
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let committedConversation: string | undefined;
      try {
        while (liveScope.current === requestScope) {
          const chunk = await reader.read();
          if (liveScope.current !== requestScope || chunk.done) break;
          buffer = (buffer + decoder.decode(chunk.value, { stream: true })).replace(/\r\n/g, "\n");
          if (buffer.length > 65_536) break;
          const frames = buffer.split("\n\n");
          buffer = frames.pop() ?? "";
          for (const frame of frames) {
            const message = parseEvent(frame);
            if (message?.event === "start" && typeof message.data.conversation === "string" &&
                message.data.conversation.length <= 500) {
              committedConversation = message.data.conversation;
            }
            if (message?.event !== "action") continue;
            const receipt = parseQueuedHandoff(message.data);
            if (receipt) {
              if (dashboardAccountId !== undefined) {
                const bound = readAccountHandoff(dashboardAccountId);
                if (bound?.id === requestId) {
                  if (receipt.status === "resolved" || receipt.status === "closed") clearAccountHandoff(dashboardAccountId, requestId);
                  else rememberAccountHandoff(dashboardAccountId, { ...bound, ticketId: receipt.ticket_id });
                }
              } else if (committedConversation) {
                // Persist the server's conversation only after a committed receipt.
                // Until then retain the original request identity across reload.
                try {
                  sessionStorage.setItem("hookstride:support:" + requestScope, committedConversation);
                  sessionStorage.removeItem("hookstride:support:new:" + requestScope);
                  setConversation(committedConversation);
                  clearPublicHandoff(requestScope, requestContext.projectId, requestId);
                } catch { /* Retain the retry record if history cannot be saved. */ }
              }
              setAutoHandoff({ scope: requestScope, requestId, stage: "queued", receipt, offer });
              // A committed receipt can open the real inbox thread; its scoped
              // polling reflects staff assignment without claiming an agent joined.
              setHumanTicket(receipt.ticket_id);
              return;
            }
          }
        }
        throw new Error("Queue receipt unavailable");
      } finally {
        await reader.cancel().catch(() => {});
      }
    } catch {
      if (liveScope.current === requestScope) setAutoHandoff({ scope: requestScope, requestId, stage: "retry", offer });
    } finally {
      if (handoffFlight.current === requestId) handoffFlight.current = null;
    }
  }

  async function sendQuestion(text: string) {
    const message = text.trim();
    if (
      busy ||
      savedProjectStatus !== "ready" ||
      message.length < 1 ||
      message.length > 1200
    )
      return;
    const requestScope = scope;
    const initialTopic = handoffTopic(message);
    const offerHandoff = (topic: HandoffTopic) =>
      setHandoff({ scope: requestScope, topic, context: extractHandoffContext(message, topic) });
    // Only a visible current offer authorizes a generic confirmation. A stale
    // verification or uncertain receipt can be resumed only by an explicit request
    // or the dedicated Retry button, never by unrelated follow-up prose.
    const declinedHandoff = declinesOrDescribesHandoff(message);
    const confirmedOffer = !declinedHandoff && confirmsHumanHandoff(message) && Boolean(contextualHandoff);
    const explicitRequest = explicitHumanRequest(message);
    setHandoff(null);
    if (declinedHandoff && activeAutoHandoff?.stage === "verify") {
      // Preserve any durable uncertain receipt for deliberate recovery, but do
      // not keep asking a user to verify after they decline human support.
      setAutoHandoff(null);
    }
    if (explicitRequest || confirmedOffer) {
      setQuestion("");
      if (!activeAutoHandoff || activeAutoHandoff.stage === "verify" || activeAutoHandoff.stage === "retry" ||
          (activeAutoHandoff.stage === "queued" && !activeTicketState)) {
        const attempt = activeAutoHandoff?.stage === "verify" || activeAutoHandoff?.stage === "retry" ?
          activeAutoHandoff.requestId : crypto.randomUUID();
        const topic = initialTopic ?? contextualHandoff?.topic ?? "other";
        const offer = contextualHandoff ?? activeAutoHandoff?.offer ?? {
          scope: requestScope, topic, context: extractHandoffContext(message, topic),
        };
        await queueHumanHandoff(attempt, requestScope, offer);
      }
      return;
    }
    if (activeTicketState || activeAutoHandoff?.stage === "queuing") return;
    if (initialTopic) {
      offerHandoff(initialTopic);
      setQuestion("");
      return;
    }
    const id = "pending-" + ++pendingMessageSequence.current;
    // A slow restoration response must not overwrite the new conversation.
    historyRequestVersion.current++;
    setBusy(true);
    setQuestion("");
    setMessages((previous) => [
      ...previous,
      { id: "user-" + id, role: "user", content: message },
      { id, role: "assistant", content: "" },
    ]);
    try {
      const response = await requestSupport("/api/support/ai", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message,
          ...(conversation ? { conversation } : {}),
          ...(projectId ? { project_id: projectId } : {}),
        }),
      });
      if (requestScope !== liveScope.current) {
        await response.body?.cancel();
        return;
      }
      if (!response.ok || !response.body) {
        const problem = (await response.json().catch(() => ({}))) as {
          detail?: string;
          message?: unknown;
          human_ticket_id?: string;
        };
        if (response.status === 409 &&
            typeof problem.human_ticket_id === "string" && handoffTicketId.test(problem.human_ticket_id)) {
          setMessages(previous => previous.filter(item => item.id !== id && item.id !== "user-" + id));
          if (humanSupportAvailable) {
            setUnsentHumanMessage(message);
            setHumanTicket(problem.human_ticket_id);
          } else {
            setQuestion(message);
            toast.error("Your message hasn’t been sent. Open your support inbox once it’s available.");
          }
          return;
        }
        if (response.status === 400 && (
          problem.detail === "Please remove credentials, verification codes and other secrets." ||
          (Array.isArray(problem.message) &&
            problem.message.includes("Please remove credentials, verification codes and other secrets.")))) {
          // The backend rejected before storing or sending this message to the AI.
          // Remove its optimistic bubble instead of displaying a pasted secret.
          setMessages(previous => previous.map(item => item.id === "user-" + id
            ? { ...item, content: "[Message omitted for credential safety]" } : item));
          throw new Error("For your security, please remove API keys, signing secrets, passwords or verification codes and try again. If you pasted a real credential, rotate or revoke it through the appropriate account controls.");
        }
        if (response.status === 429 && problem.detail === "Start a new support conversation.") {
          setConversationLimit(true);
        }
        throw new Error(problem.detail || "We couldn’t answer your question. Please try again or contact our support team.");
      }
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let finished = false;
      while (true) {
        if (requestScope !== liveScope.current) {
          await reader.cancel();
          return;
        }
        const read = await reader.read();
        if (requestScope !== liveScope.current) {
          await reader.cancel();
          return;
        }
        if (read.done) break;
        buffer = (buffer + decoder.decode(read.value, { stream: true }))
          .replace(/\r\n/g, "\n");
        const frames = buffer.split("\n\n");
        buffer = frames.pop() ?? "";
        for (const frame of frames) {
          const parsed = parseEvent(frame);
          if (!parsed) continue;
          const { event: name, data } = parsed;
          if (name === "start") {
            if (typeof data.conversation === "string") {
              setConversation(data.conversation);
              sessionStorage.setItem(
                "hookstride:support:" + scope,
                data.conversation,
              );
              sessionStorage.removeItem("hookstride:support:new:" + scope);
            }
            if (Array.isArray(data.references)) {
              const refs = data.references.filter(
                (ref): ref is Reference =>
                  Boolean(ref) &&
                  typeof ref === "object" &&
                  typeof ref.title === "string" &&
                  typeof ref.url === "string" &&
                  safeSupportHref(ref.url) !== null,
              );
              setMessages((previous) =>
                previous.map((item) =>
                  item.id === id ? { ...item, references: refs } : item,
                ),
              );
            }
          } else if (name === "action" && isSupportAction(data.kind)) {
            const action = data.kind;
            if (action === "ticket") {
              // The server emits this action only for a reviewed escalation.
              // Generic asks (e.g. payment disputes) also need a visible offer.
              if (!declinedHandoff) offerHandoff(handoffTopic(message, true) ?? "other");
              continue;
            }
            setMessages((previous) =>
              previous.map((item) =>
                item.id === id ? { ...item, action } : item,
              ),
            );
          } else if (name === "delta" && typeof data.text === "string") {
            setMessages((previous) =>
              previous.map((item) =>
                item.id === id
                  ? { ...item, content: item.content + data.text }
                  : item,
              ),
            );
          } else if (name === "done" && typeof data.id === "string") {
            setMessages((previous) =>
              previous.map((item) =>
                item.id === id ? { ...item, id: data.id as string } : item,
              ),
            );
            finished = true;
          } else if (name === "error") {
            throw new Error(
              typeof data.detail === "string"
                ? data.detail
                : "Support could not answer.",
            );
          }
        }
      }
      if (!finished)
        throw new Error("The connection was interrupted. Please retry.");
    } catch (error) {
      if (requestScope !== liveScope.current) return;
      const detail =
        error instanceof Error ? error.message : "Support could not answer.";
      setMessages((previous) =>
        previous.map((item) =>
          item.id === id
            ? { ...item, content: detail, references: [], action: undefined }
            : item,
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
      const response = await requestSupport("/api/support/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ conversation, message_id: messageId, helpful }),
      });
      if (!response.ok) throw new Error("Could not save feedback");
      setMessages((previous) =>
        previous.map((message) =>
          message.id === messageId
            ? { ...message, feedback: helpful ? 1 : -1 }
            : message,
        ),
      );
      toast.success("Feedback received");
    } catch {
      toast.error("Could not save feedback");
    }
  }

  async function createTicket(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (supportSending.current || !inboxProbeComplete) return;
    if (accountOnly && !(acceptsInboxTickets && humanSupportAvailable)) {
      setTicketError("The signed-in inbox could not be confirmed. Reopen support to check it again.");
      return;
    }
    supportSending.current = true;
    setTicketError("");
    setTicketBusy(true);
    const form = event.currentTarget;
    const fields = Object.fromEntries(new FormData(form));
    const attachment = fields.attach === "on" ? ticketContext : null;
    const inboxRequested = acceptsInboxTickets && humanSupportAvailable;
    delete fields.attach;
    // Authenticated members use their verified email when this field is blank.
    const replyEmail = String(fields.email || "").trim();
    if (replyEmail) fields.email = replyEmail;
    else delete fields.email;
    try {
      const response = await requestSupport("/api/support/tickets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...fields,
          subject: "Support conversation",
          category: contextualHandoff?.topic === "integration" ? "technical" : contextualHandoff?.topic ?? "other",
          description: String(fields.description ?? "").trim(),
          ...(inboxRequested ? { inbox_version: 1 } : {}),
          ...(!inboxRequested && !attachment?.projectId && replyEmail ? { guest_portal: true } : {}),
          ...(attachment ? { conversation: attachment.conversation } : {}),
          ...(attachment?.projectId ? { project_id: attachment.projectId } : {}),
        }),
      });
      const data = (await response.json()) as {
        detail?: string;
        reference?: string;
        ticket_id?: string;
        guest_ticket_id?: string;
        in_app?: boolean;
      };
      if (!response.ok || !data.reference) {
        throw new Error(data.detail || "We couldn’t send your message. Please try again.");
      }
      setTicketReference(data.reference);
      const locator = data.guest_ticket_id;
      setGuestTicket(
        typeof locator === "string" &&
        /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(locator)
          ? locator : "",
      );
      if (inboxRequested && data.in_app === true && typeof data.ticket_id === "string") {
        setUnsentHumanMessage(response.status === 200 ? String(fields.description ?? "").trim() : "");
        setShowTicket(false);
        setHumanTicket(data.ticket_id);
      }
      if (response.status !== 200) toast.success("Message sent to support");
    } catch (error) {
      setTicketError(error instanceof Error ? error.message : "Could not send your message. Please try again.");
    } finally {
      supportSending.current = false;
      setTicketBusy(false);
    }
  }


  const supportActions = (
    <div className="hs-support-quick-actions" role="group" aria-label="More support options">
      {humanSupportAvailable && (
        <button
          type="button"
          disabled={busy || ticketBusy || historyDeleting}
          onClick={() => setHumanTicket("")}
        >
          My support tickets{unreadSupport > 0 ? " (" + unreadSupport + " new)" : ""}
        </button>
      )}
    </div>
  );

  return (
    <div className="hs-support" data-scope={scope} ref={widgetRef}>
      {open && (
        <section
          className="hs-support-panel"
          id="hs-support-panel"
          role="dialog"
          aria-labelledby="hs-support-title"
        >
          <header className="hs-support-header">
            <div className="hs-support-heading">
              <h2 className="hs-support-title" id="hs-support-title" ref={supportTitleRef} tabIndex={-1}>Hookstride Support</h2>

            </div>
            <div className="hs-support-header-actions">
              {humanTicket === null && !showTicket && (
                <button
                  type="button"
                  className="hs-support-new-chat"
                  onClick={() => {
                    if (showHistory) setShowHistory(false);
                    else void openHistory();
                  }}
                  disabled={busy || ticketBusy || historyDeleting}
                  aria-label={
                    showHistory
                      ? "Back to conversation"
                      : "Conversation history"
                  }
                  title={
                    showHistory
                      ? "Back to conversation"
                      : "Conversation history"
                  }
                >
                  <History size={15} aria-hidden="true" />

                </button>
              )}
              {humanTicket === null && !showTicket &&

                (conversation || messages.length > 0) && (
                  <button
                    type="button"
                    className="hs-support-new-chat"
                    onClick={startNewChat}
                    disabled={busy || ticketBusy || historyDeleting || activeAutoHandoff?.stage === "retry" || activeAutoHandoff?.stage === "queuing"}
                    aria-label="New chat"
                    title="Start a new conversation"
                  >
                    <Plus size={15} aria-hidden="true" />

                  </button>
                )}
              {humanTicket === null && !showTicket &&

                conversation && (
                  <button
                    type="button"
                    aria-label="Delete this conversation"
                    title="Delete this conversation"
                    disabled={busy || ticketBusy || historyDeleting}
                    onClick={() => void deleteHistory()}
                  >
                    <Trash2 size={15} aria-hidden="true" />
                  </button>
                )}
              <button
                type="button"
                onClick={() => {
                  setOpen(false);
                  requestAnimationFrame(() => supportToggleRef.current?.focus());
                }}
                aria-label="Close support"
              >
                <X size={18} />
              </button>
            </div>
          </header>
          {humanTicket !== null ? (
            <HumanSupportThread
              key={humanTicket}
              initialTicket={humanTicket}
              initialDraft={humanTicket ? unsentHumanMessage : ""}
              canReturn={!activeTicketState || activeAutoHandoff?.stage !== "queued" || activeAutoHandoff.receipt.ticket_id !== humanTicket}
              onStatus={({ id, status, assigned }) => {
                if (status !== "open" && status !== "in_progress" && status !== "resolved" && status !== "closed") return;
                if (dashboardAccountId !== undefined && (status === "resolved" || status === "closed")) {
                  const bound = readAccountHandoff(dashboardAccountId);
                  if (bound?.ticketId === id) clearAccountHandoff(dashboardAccountId, bound.id);
                }
                setAutoHandoff(previous => previous?.scope === scope && previous.stage === "queued" &&
                  previous.receipt.ticket_id === id &&
                  (previous.receipt.status !== status || previous.receipt.assigned !== assigned)
                  ? { ...previous, receipt: { ...previous.receipt, status, assigned } }
                  : previous);
              }}
              onBack={() => {
                setUnsentHumanMessage("");
                setHumanTicket(null);
                if (activeAutoHandoff?.stage === "queued" && !activeTicketState) resetConversation();
              }}
            />
          ) : showHistory ? (
            <div
              className="hs-support-messages"
              aria-label="Conversation history"
            >
              {historyLoading && <p role="status">Loading conversations…</p>}
              {historyError && <p role="alert">{historyError}</p>}
              {!historyLoading &&
                !historyError &&
                historyItems.length === 0 && (<>
                  <p>{accountOnly ? "No previous conversations for this account." : "No previous conversations for this project."}</p>
                  <button type="button" className="hs-support-back" onClick={startNewChat}
                    disabled={busy || ticketBusy || historyDeleting || activeAutoHandoff?.stage === "retry" || activeAutoHandoff?.stage === "queuing"}>Start a new conversation</button>
                </>)}
              {historyItems.length > 0 && (
                <button
                  type="button"
                  className="hs-support-history-clear"
                  disabled={
                    busy || ticketBusy || historyDeleting || historyLoading
                  }
                  onClick={() => void deleteHistory(undefined, true)}
                >
                  Clear this history
                </button>
              )}
              {historyDeleting && (
                <p role="status">Deleting conversation history…</p>
              )}
              {!historyLoading &&
                historyItems.map((item) => (
                  <div
                    key={item.conversation}
                    className="hs-support-history-row"
                  >
                    <button
                      type="button"
                      className="hs-support-project-choice"
                      disabled={
                        busy || ticketBusy || historyDeleting || historyLoading
                      }
                      onClick={() => void selectHistory(item)}
                    >
                      <strong>{item.title}</strong>
                      <span>
                        {new Date(item.updated_at).toLocaleDateString()}
                      </span>
                    </button>
                    <button
                      type="button"
                      className="hs-support-history-delete"
                      aria-label={"Delete conversation: " + item.title}
                      disabled={
                        busy || ticketBusy || historyDeleting || historyLoading
                      }
                      onClick={() => void deleteHistory(item)}
                    >
                      <Trash2 size={16} aria-hidden="true" />
                    </button>
                  </div>
                ))}
            </div>
          ) : !accountOnly && showProjectPicker ? (
            <SupportProjectPicker

              onBack={() => setShowProjectPicker(false)}
              onSelect={(id) => {
                // The explicit selection wins over an outstanding restoration.
                savedProjectVersionRef.current++;
                sessionStorage.setItem(
                  "hookstride:support:selected-project",
                  id,
                );
                // Carry the original read-only ID question into the selected
                // project's composer; the user should not need to retype it.
                const lastQuestion =
                  [...messages].reverse().find((item) => item.role === "user")
                    ?.content ?? "";
                setSelectedProject(id);
                setSavedProjectStatus("ready");
                setShowProjectPicker(false);
                setConversation("");
                setMessages([]);
                setQuestion((current) => current || lastQuestion);
              }}
            />
          ) : showTicket && contextualHandoff ? (
            <div className="hs-support-ticket-view">
              <button
                type="button"
                className="hs-support-back"
                disabled={ticketBusy}
                onClick={() => setShowTicket(false)}
              >
                ← Back to conversation
              </button>
              {ticketReference ? (
                <div className="hs-support-confirmation" role="status">
                  <Check size={24} />
                  <h3>Request received</h3>
                  <p>
                    Reference: <strong>{ticketReference}</strong>
                  </p>
                  {guestTicket ? (
                    <Link className="underline" href={"/support/ticket?guest_ticket=" + encodeURIComponent(guestTicket)}>
                      Verify your email to follow the conversation
                    </Link>
                  ) : (
                    <p>Keep your reference number for follow-up. No agent has joined this chat.</p>
                  )}
                </div>
              ) : (
                <form
                  className="hs-support-ticket-form"
                  onSubmit={createTicket}
                  aria-busy={ticketBusy}
                >
                  <h3 ref={ticketTitleRef} tabIndex={-1}>Contact a person</h3>
                  {inboxProbeComplete && (
                    acceptsInboxTickets && humanSupportAvailable
                      ? <p>Our team will reply here when available.</p>
                      : <p>{accountOnly ? "The signed-in inbox is currently unavailable." : "Our team can reply by email. Enter your email if you’re not signed in."}</p>
                  )}
                  <p>
                    Tell our team what happened and what you expected. Leave out
                    credentials, recovery codes and private event payloads.
                  </p>
                  {ticketContext && (
                    <label className="hs-support-checkbox">
                      <input type="checkbox" name="attach" />
                      <span>Attach this conversation for the support agent to review.</span>
                    </label>
                  )}
                  {!accountOnly && !(acceptsInboxTickets && humanSupportAvailable) && <label>
                    Reply email
                    <input
                      name="email"
                      type="email"
                      maxLength={254}
                      placeholder="you@example.com"
                      aria-describedby="hs-support-reply-email-hint"
                    />
                    <small id="hs-support-reply-email-hint">{humanSupportAvailable
                      ? "Leave blank to use your verified email."
                      : "Enter your email if you’re not signed in."}</small>
                  </label>}
                  <label>
                    Your message
                    <textarea
                      name="description"
                      defaultValue={ticketDraft}
                      minLength={15}
                      maxLength={4000}
                      rows={5}
                      required
                      placeholder="Tell us what happened."
                    />
                  </label>
                  {!inboxProbeComplete && <p role="status">Connecting to support…</p>}
                  {ticketError && <p className="hs-support-form-error" role="alert">{ticketError}</p>}
                  <button
                    type="submit"
                    className="hs-support-primary"
                    disabled={ticketBusy || !inboxProbeComplete || (accountOnly && !(acceptsInboxTickets && humanSupportAvailable))}
                  >
                    {ticketBusy ? "Sending…" : "Send to support"}
                  </button>
                </form>
              )}
            </div>
          ) : (
            <>
              <div className="hs-support-messages" role="log" aria-label="Support conversation" aria-live="polite">
                {!conversation && messages.length === 0 && !busy && !activeAutoHandoff && !contextualHandoff && (
                  <>
                    <div className="hs-support-message hs-support-assistant">
                      <span>Hookstride Support</span>
                      <div className="hs-support-bubble">
                        <p>Hi! I’m Hookstride’s support assistant. How can I help you today? If you’d prefer to speak with someone from our team, just let me know.</p>
                      </div>
                    </div>
                    <p className="hs-support-private-reminder"><ShieldAlert size={14} aria-hidden="true" />Never share API keys, signing secrets or OTP codes.</p>
                    <div className="hs-support-prompt-chips">
                      {QUICK_PROMPTS.map((prompt) => (
                        <button key={prompt} type="button" disabled={busy || ticketBusy || savedProjectStatus !== "ready"} onClick={() => void sendQuestion(prompt)}>{prompt}</button>
                      ))}
                    </div>
                  </>
                )}
                {messages.map((message) => (
                  <div
                    key={message.id}
                    className={"hs-support-message hs-support-" + message.role}
                  >
                    <span>
                      {message.role === "assistant" ? "Hookstride Support" : "You"}
                    </span>
                    {message.role === "assistant" ? (
                      <div className="hs-support-bubble">
                        <SupportMarkdown
                          content={message.content || (busy ? "Preparing your response…" : "")}
                        />
                      </div>
                    ) : (
                      <p>{message.content}</p>
                    )}
                    {!accountOnly && message.role === "assistant" && message.action === "select_project" && (
                      <div className="hs-support-quick-actions">
                        <button
                          type="button"
                          className="hs-support-primary"
                          onClick={() =>
                            openSuggestedAction(message.action!)
                          }
                          disabled={
                            busy ||
                            ticketBusy ||
                            historyDeleting
                          }
                        >
                          Choose a project →
                        </button>
                      </div>
                    )}
                    {message.role === "assistant" &&
                      Boolean(message.references?.length) && (
                        <div className="hs-support-references">
                          <small>Related documentation</small>
                          {message.references?.map((reference, index) => {
                            const href = safeSupportHref(reference.url);
                            return href ? (
                              <a
                                key={reference.url + index}
                                href={href}
                                rel="noopener noreferrer"
                              >
                                {reference.title}
                              </a>
                            ) : null;
                          })}
                        </div>
                      )}
                    {message.role === "assistant" &&
                      !message.id.startsWith("pending-") &&
                      conversation && (
                        <div className="hs-support-feedback">
                          <span>Was this helpful?</span>
                          <button
                            type="button"
                            aria-label="Helpful answer"
                            aria-pressed={message.feedback === 1}
                            onClick={() => feedback(message.id, true)}
                          >
                            Yes
                          </button>
                          <button
                            type="button"
                            aria-label="Unhelpful answer"
                            aria-pressed={message.feedback === -1}
                            onClick={() => feedback(message.id, false)}
                          >
                            No
                          </button>
                        </div>
                      )}
                  </div>
                ))}
                {conversationLimit && (
                  <div className="hs-support-safety hs-support-contextual-handoff" aria-label="Conversation limit">
                    <p>This conversation has reached its message limit. Start a new conversation to keep asking questions.</p>
                    <button type="button" onClick={startNewChat}
                      disabled={busy || ticketBusy || historyDeleting || activeAutoHandoff?.stage === "retry" || activeAutoHandoff?.stage === "queuing"}>
                      Start a new conversation
                    </button>
                  </div>
                )}
                {activeAutoHandoff && (
                  <div className="hs-support-safety hs-support-contextual-handoff" aria-label="Human support status">
                    {activeAutoHandoff.stage === "queuing" && <p role="status">Requesting human support…</p>}
                    {activeAutoHandoff.stage === "verify" && (
                      <>
                        <p>Sign in to verify your account before we can queue a human support request.</p>
                        <div className="hs-support-quick-actions">
                          <Link href="/login">Sign in to verify →</Link>
                          <Link href={handoffHref(activeAutoHandoff.offer?.topic ?? "other")} onNavigate={() => {
                            if (activeAutoHandoff.offer) stageSupportHandoff(activeAutoHandoff.offer.topic, activeAutoHandoff.offer.context);
                            setOpen(false);
                          }}>Open support contact form →</Link>
                        </div>
                      </>
                    )}
                    {activeAutoHandoff.stage === "unavailable" && <p role="status">This request could not be verified. Check My support tickets before creating another ticket.</p>}
                    {activeAutoHandoff.stage === "retry" && (
                      <>
                        <p>We couldn’t confirm whether your request was queued. Retrying won’t create a second ticket.</p>
                        <button type="button" onClick={() => void queueHumanHandoff(activeAutoHandoff.requestId, activeAutoHandoff.scope)}>Retry handoff</button>
                      </>
                    )}
                    {activeAutoHandoff.stage === "queued" && (
                      <>
                        <p role="status">{!activeTicketState
                          ? "Ticket " + activeAutoHandoff.receipt.reference + " is " + activeAutoHandoff.receipt.status + "."
                          : activeAutoHandoff.receipt.assigned
                            ? "A support agent has been assigned to ticket " + activeAutoHandoff.receipt.reference + "."
                            : "Ticket " + activeAutoHandoff.receipt.reference + " is queued for a member of our support team. No agent has joined this chat yet."}</p>
                        {humanSupportAvailable && <button type="button"
                          onClick={() => setHumanTicket(activeAutoHandoff.receipt.ticket_id)}>Open queued ticket</button>}
                      </>
                    )}
                  </div>
                )}
                {contextualHandoff && (
                  <div className="hs-support-safety hs-support-contextual-handoff" aria-label="Support ticket offer">
                    <p>{contextualHandoff.topic === "account"
                      ? "Our team can help you start account recovery. You’ll need to verify ownership."
                      : contextualHandoff.topic === "integration"
                        ? "Our team can investigate a delivery issue that’s still happening."
                        : contextualHandoff.topic === "billing"
                          ? "Our team can review your payment or billing question."
                          : "You can send a message to a member of our support team."}</p>
                    <div className="hs-support-quick-actions">
                      <Link href={handoffHref(contextualHandoff.topic)} onNavigate={() => {
                        stageSupportHandoff(contextualHandoff.topic, contextualHandoff.context);
                        setOpen(false);
                      }}>Open support ticket form →</Link>
                      <button type="button" disabled={busy || ticketBusy || historyDeleting}
                        onClick={() => void sendQuestion("Submit the request now")}>
                        Request a person
                      </button>
                      {inboxProbeComplete && <button type="button" disabled={ticketBusy || historyDeleting}
                        onClick={() => openHumanTicket(contextualHandoff)}>
                        Write ticket here
                      </button>}
                    </div>
                  </div>
                )}
                <div ref={bottom} />
              </div>
              {savedProjectStatus === "loading" && (
                <p role="status">Checking your saved project…</p>
              )}
              {savedProjectStatus === "error" && (
                <div role="alert">
                  We couldn’t verify your saved project.
                  <button
                    type="button"
                    onClick={() => {
                      savedProjectVersionRef.current++;
                      sessionStorage.removeItem(
                        "hookstride:support:selected-project",
                      );
                      setSelectedProject(undefined);
                      setSavedProjectStatus("ready");
                    }}
                  >
                    Continue without a project
                  </button>
                </div>
              )}
              <div className="hs-support-footer">
                {handoffStorageError && <p role="alert">Could not preserve a safe retry in this browser. No request was sent.</p>}
                <form className="hs-support-composer" onSubmit={send}>
                  <label
                    htmlFor="hs-support-question"
                    className="hs-support-sr-only"
                  >
                    Your support question
                  </label>
                  <textarea
                    id="hs-support-question"
                    value={question}
                    rows={2}
                    maxLength={1200}
                    disabled={savedProjectStatus !== "ready" || activeTicketState || activeAutoHandoff?.stage === "queuing"}
                    placeholder="Ask about delivery, or say 'talk to an engineer'..."
                    onChange={(e) => setQuestion(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                        e.preventDefault();
                        e.currentTarget.form?.requestSubmit();
                      }
                    }}
                  />
                  <button
                    type="submit"
                    disabled={
                      busy ||
                      activeTicketState ||
                      activeAutoHandoff?.stage === "queuing" ||
                      savedProjectStatus !== "ready" ||
                      question.trim().length < 1
                    }
                    aria-label="Send question"
                  >
                    Send
                  </button>
                </form>
                {supportActions}
              </div>
            </>
          )}
          {humanTicket === null && !showTicket && (showHistory || showProjectPicker) && (
            <div className="hs-support-footer hs-support-footer-actions">{supportActions}</div>
          )}
        </section>
      )}
      <button
        type="button"
        className="hs-support-toggle"
        ref={supportToggleRef}
        hidden={open}
        aria-label={open ? "Close Hookstride Support" : "Open Hookstride Support"}
        aria-haspopup="dialog"
        aria-controls={open ? "hs-support-panel" : undefined}
        aria-expanded={open}
        onClick={() => {
          if (open) {
            setOpen(false);
          } else openSupport();
        }}
      >
        <MessageSquare size={16} aria-hidden="true" />
        <span>{open ? "Close" : "Support"}</span>
        {!open && unreadSupport > 0 && <span aria-label={unreadSupport + " tickets with new replies"} className="hs-support-unread">{unreadSupport > 99 ? "99+" : unreadSupport}</span>}
      </button>
    </div>
  );
}
