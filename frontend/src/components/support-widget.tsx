"use client";

import { FormEvent, useEffect, useLayoutEffect, useRef, useState } from "react";
import { usePathname } from "next/navigation";
import toast from "react-hot-toast";
import {
  ArrowUp,
  Check,
  Maximize2,
  Minimize2,
  History,
  MessageCircle,
  Plus,
  Trash2,
  X,
} from "lucide-react";
import {
  SupportMarkdown,
  safeSupportHref,
} from "@/components/support-markdown";
import { SupportDestinationSetup } from "@/components/support-destination-setup";
import { SupportProjectActions } from "@/components/support-project-actions";
import { SupportProjectPicker } from "@/components/support-project-picker";
import { HumanSupportThread } from "@/components/human-support-thread";

type Reference = { title: string; url: string };
type HistoryItem = { conversation: string; title: string; updated_at: string };
type SupportAction =
  | "destination"
  | "destination_edit"
  | "project_actions"
  | "ticket"
  | "select_project";

function isSupportAction(value: unknown): value is SupportAction {
  return (
    value === "destination" ||
    value === "destination_edit" ||
    value === "project_actions" ||
    value === "ticket" ||
    value === "select_project"
  );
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
  const projectOnPage = pathname?.match(
    /^\/dashboard\/projects\/([a-f0-9-]{36})(?:\/|$)/i,
  )?.[1];
  const [linkedProject, setLinkedProject] = useState<string | undefined>();
  // A project-scoped documentation link can keep Support in context. This
  // client-side value never grants permission: the API revalidates membership.
  useEffect(() => {
    const candidate = new URLSearchParams(window.location.search).get(
      "support_project_id",
    );
    // eslint-disable-next-line react-hooks/set-state-in-effect -- Read browser URL state after hydration.
    setLinkedProject(
      candidate && /^[a-f0-9-]{36}$/i.test(candidate) ? candidate : undefined,
    );
  }, [pathname]);
  const [selectedProject, setSelectedProject] = useState<string | undefined>();
  const savedProjectVersionRef = useRef(0);
  // Do not start a public conversation while validating a saved project.
  const [savedProjectStatus, setSavedProjectStatus] = useState<
    "loading" | "ready" | "error"
  >("loading");
  useEffect(() => {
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
  }, []);
  const projectId = projectOnPage || linkedProject || selectedProject;
  const scope = projectId || "public";
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [nudgePath, setNudgePath] = useState<string | null>(null);
  // Clear the visible greeting when leaving its page; the session flag remains.
  if (nudgePath !== null && nudgePath !== pathname) setNudgePath(null);
  const [showTicket, setShowTicket] = useState(false);
  const [ticketError, setTicketError] = useState("");
  const [ticketContext, setTicketContext] = useState<{ conversation: string; projectId?: string } | null>(null);
  const [inboxAvailable, setInboxAvailable] = useState(false);
  const [humanTicket, setHumanTicket] = useState<string | null>(null);
  const [unreadSupport, setUnreadSupport] = useState(0);
  const dashboardPage = Boolean(pathname?.startsWith("/dashboard"));
  // Offer assistance on public product pages as well as the dashboard, but not
  // during sign-in, verification, checkout, or account recovery flows.
  const greetingPage = Boolean(pathname && (dashboardPage || pathname === "/" || /^\/(?:pricing|integrations|docs|how-it-works|compare|use-cases|guides|tools)(?:\/|$)/.test(pathname)));
  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let controller: AbortController | undefined;
    const refresh = async () => {
      if (cancelled) return;
      if ((dashboardPage || open) && !document.hidden) {
        controller = new AbortController();
        try {
          const response = await fetch("/api/support/human?unread=1", {cache: "no-store", signal: controller.signal});
          if (!cancelled) {
            if (response.ok) {
              const data = (await response.json()) as {unread_count?: number};
              if (!cancelled) {
                const count = data.unread_count;
                const valid = typeof count === "number" && Number.isSafeInteger(count) && count >= 0;
                setInboxAvailable(valid);
                setUnreadSupport(valid ? count : 0);
              }
            } else if ([401, 403, 404, 410].includes(response.status)) {
              setInboxAvailable(false);
              setUnreadSupport(0);
              setHumanTicket(null);
            }
          }
        } catch { /* Keep the last known count on a temporary network failure. */ }
      }
      if (!cancelled) timer = setTimeout(refresh, 30000);
    };
    if (dashboardPage || open) void refresh();
    else {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- Clear private badge outside the authenticated dashboard.
      setUnreadSupport(0);
    }
    return () => { cancelled = true; controller?.abort(); clearTimeout(timer); };
  }, [dashboardPage, open, pathname]);
  const [showDestination, setShowDestination] = useState(false);
  const [showActions, setShowActions] = useState(false);
  const [activeActionProject, setActiveActionProject] = useState<
    string | undefined
  >();
  const [projectAction, setProjectAction] = useState<
    "destination.update" | undefined
  >();
  const [suggestNetFromCom, setSuggestNetFromCom] = useState(false);
  const [showProjectPicker, setShowProjectPicker] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [historyItems, setHistoryItems] = useState<HistoryItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState("");
  const [historyDeleting, setHistoryDeleting] = useState(false);
  const [actionOpening, setActionOpening] = useState(false);
  const [messages, setMessages] = useState<Message[]>([]);
  const [conversation, setConversation] = useState("");
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [ticketBusy, setTicketBusy] = useState(false);
  const supportSending = useRef(false);
  const [unsentHumanMessage, setUnsentHumanMessage] = useState("");
  const [ticketReference, setTicketReference] = useState("");
  const bottom = useRef<HTMLDivElement | null>(null);
  const widgetRef = useRef<HTMLDivElement | null>(null);
  // Lock the panel before credential-producing requests start; the modal
  // cannot protect a secret that has not yet arrived in the browser.
  const credentialGuardRef = useRef(false);
  const [credentialGuardActive, setCredentialGuardActive] = useState(false);
  // Delay changing the action view until one-time credentials are acknowledged.
  const appliedScopeRef = useRef<string | null>(null);
  function setCredentialGuard(locked: boolean) {
    credentialGuardRef.current = locked;
    setCredentialGuardActive(locked);
  }
  const pendingMessageSequence = useRef(0);
  const historyRequestVersion = useRef(0);
  const historyListVersion = useRef(0);
  const actionOpeningVersion = useRef(0);
  const liveScope = useRef(scope);
  useLayoutEffect(() => {
    liveScope.current = scope;
  }, [scope]);

  useEffect(() => {
    if (!open) return;
    const hasOneTimeCredential = () =>
      Boolean(document.querySelector("dialog.hs-secret-dialog[open]"));
    const dismissOutside = (event: PointerEvent) => {
      if (credentialGuardRef.current || hasOneTimeCredential()) return;
      if (
        widgetRef.current &&
        !event.composedPath().includes(widgetRef.current)
      ) {
        setOpen(false);
      }
    };
    const dismissEscape = (event: KeyboardEvent) => {
      if (
        event.key === "Escape" &&
        !credentialGuardRef.current &&
        !hasOneTimeCredential()
      )
        setOpen(false);
    };
    document.addEventListener("pointerdown", dismissOutside);
    document.addEventListener("keydown", dismissEscape);
    return () => {
      document.removeEventListener("pointerdown", dismissOutside);
      document.removeEventListener("keydown", dismissEscape);
    };
  }, [open]);

  useEffect(() => {
    if (credentialGuardActive || appliedScopeRef.current === scope) return;
    appliedScopeRef.current = scope;
    let cancelled = false;
    const requestVersion = ++historyRequestVersion.current;
    // Invalidate history-list responses from another project before resetting UI.
    historyListVersion.current++;
    setShowHistory(false);
    setHistoryItems([]);
    setHistoryError("");
    setHistoryLoading(false);
    setHistoryDeleting(false);
    const key = "hookstride:support:" + scope;
    const fresh =
      sessionStorage.getItem("hookstride:support:new:" + scope) === "1";
    const saved = fresh ? "" : (sessionStorage.getItem(key) ?? "");
    setHumanTicket(null);
    setConversation(saved);
    setMessages([]);
    // Human support remains available while AI project context changes.
    setShowDestination(false);
    setShowActions(false);
    setActiveActionProject(undefined);
    setShowProjectPicker(false);
    const query = new URLSearchParams();
    if (saved) query.set("conversation", saved);
    else if (projectId) query.set("project_id", projectId);
    if (fresh) return;
    fetch("/api/support/ai?" + query.toString(), { cache: "no-store" })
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
          if (data.human_ticket_id) setHumanTicket(data.human_ticket_id);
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
  }, [scope, projectId, credentialGuardActive]);

  useEffect(() => {
    if (!greetingPage || !pathname || open || messages.length > 0 || sessionStorage.getItem(NUDGE_KEY)) return;
    let timer: number;
    const offerGreeting = () => {
      if (sessionStorage.getItem(NUDGE_KEY)) return;
      // Do not consume the session's greeting while it would be hidden.
      if (document.visibilityState !== "visible" || document.querySelector("[data-cookie-notice]")) {
        timer = window.setTimeout(offerGreeting, 1000);
        return;
      }
      sessionStorage.setItem(NUDGE_KEY, "1");
      setNudgePath(pathname);
    };
    timer = window.setTimeout(offerGreeting, 15000);
    return () => window.clearTimeout(timer);
  }, [greetingPage, pathname, open, messages.length]);

  function dismissNudge() {
    sessionStorage.setItem(NUDGE_KEY, "1");
    setNudgePath(null);
  }

  async function openProjectActions(
    initialAction?: "destination.update",
    suggestion = false,
  ) {
    if (!projectId || busy || ticketBusy || historyDeleting || actionOpening)
      return;
    const requestScope = liveScope.current;
    const requestVersion = ++actionOpeningVersion.current;
    setActionOpening(true);
    try {
      const response = await fetch(
        "/api/support/project-actions?project_id=" +
          encodeURIComponent(projectId),
        { cache: "no-store" },
      );
      if (!response.ok) {
        const body = (await response.json().catch(() => ({}))) as {
          detail?: string;
        };
        throw new Error(
          response.status === 404
            ? "Project assistance isn't available on this environment yet."
            : body.detail || "Project assistance is unavailable.",
        );
      }
      if (
        requestScope !== liveScope.current ||
        requestVersion !== actionOpeningVersion.current ||
        credentialGuardRef.current
      )
        return;
      setShowTicket(false);
      setShowDestination(false);
      setProjectAction(initialAction);
      setSuggestNetFromCom(suggestion);
      setActiveActionProject(projectId);
      setShowActions(true);
    } catch (error) {
      if (
        requestScope === liveScope.current &&
        requestVersion === actionOpeningVersion.current
      ) {
        toast.error(
          error instanceof Error
            ? error.message
            : "Project assistance is unavailable.",
        );
      }
    } finally {
      if (requestVersion === actionOpeningVersion.current)
        setActionOpening(false);
    }
  }

  function cancelActionLookup() {
    actionOpeningVersion.current++;
    setActionOpening(false);
  }

  function openSupport() {
    dismissNudge();
    setOpen(true);
  }

  function openHumanTicket() {
    cancelActionLookup();
    setTicketReference("");
    setUnsentHumanMessage("");
    setTicketError("");
    setTicketContext(conversation && savedProjectStatus === "ready" ? { conversation, projectId } : null);
    setShowHistory(false);
    setShowProjectPicker(false);
    setShowActions(false);
    setShowDestination(false);
    setShowTicket(true);
  }

  function openDestinationForm() {
    if (!projectId || busy || ticketBusy || historyDeleting) return;
    cancelActionLookup();
    setShowTicket(false);
    setShowProjectPicker(false);
    setShowActions(false);
    setActiveActionProject(projectId);
    setShowDestination(true);
  }

  function openSuggestedAction(action: SupportAction, requestText = "") {
    if (action === "select_project" && savedProjectStatus === "ready")
      setShowProjectPicker(true);
    if (action === "ticket") openHumanTicket();
    if (action === "destination") openDestinationForm();
    if (action === "project_actions") void openProjectActions();
    if (action === "destination_edit") {
      const suggestsNet =
        /\.net\b/i.test(requestText) &&
        /\.com\b/i.test(requestText) &&
        /\b(?:instead|insted|replace|change|switch|use)\b/i.test(requestText);
      void openProjectActions("destination.update", suggestsNet);
    }
  }

  function startNewChat() {
    if (busy || ticketBusy || historyDeleting || savedProjectStatus !== "ready")
      return;
    resetConversation();
  }

  function resetConversation() {
    cancelActionLookup();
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
    setQuestion("");
    setShowTicket(false);
    setShowDestination(false);
    setShowActions(false);
    setShowProjectPicker(false);
    setTicketReference("");
  }

  async function deleteHistory(item?: HistoryItem, clearAll = false) {
    if (
      busy ||
      ticketBusy ||
      historyDeleting ||
      credentialGuardRef.current ||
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
    cancelActionLookup();
    historyRequestVersion.current++;
    const version = ++historyListVersion.current;
    const deletionScope = scope;
    const active = conversation;
    setHistoryDeleting(true);
    setHistoryError("");
    try {
      const response = await fetch("/api/support/ai", {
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
          const current = await fetch(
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
    cancelActionLookup();
    const requestVersion = ++historyListVersion.current;
    setShowHistory(true);
    setHistoryLoading(true);
    setHistoryError("");
    try {
      const query = new URLSearchParams({ history: "1" });
      if (projectId) query.set("project_id", projectId);
      const response = await fetch("/api/support/ai?" + query.toString(), {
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
    if (busy || ticketBusy || historyDeleting) return;
    const requestVersion = ++historyRequestVersion.current;
    historyListVersion.current++;
    setHistoryLoading(true);
    setHistoryError("");
    try {
      const response = await fetch(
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

  async function sendQuestion(value: string) {
    const message = value.trim();
    if (
      busy ||
      savedProjectStatus !== "ready" ||
      message.length < 1 ||
      message.length > 1200
    )
      return;
    const requestScope = scope;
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
      const response = await fetch("/api/support/ai", {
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
        };
        if (response.status === 409) setHumanTicket("");
        throw new Error(problem.detail || "Support could not answer.");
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
      const response = await fetch("/api/support/feedback", {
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
    if (supportSending.current) return;
    supportSending.current = true;
    setTicketError("");
    setTicketBusy(true);
    const form = event.currentTarget;
    const fields = Object.fromEntries(new FormData(form));
    const attachment = fields.attach === "on" ? ticketContext : null;
    delete fields.attach;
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
          subject: "Support conversation",
          category: "other",
          description: String(fields.description ?? "").trim(),
          ...(attachment ? { conversation: attachment.conversation } : {}),
          ...(attachment?.projectId ? { project_id: attachment.projectId } : {}),
        }),
      });
      const data = (await response.json()) as {
        detail?: string;
        reference?: string;
        ticket_id?: string;
        in_app?: boolean;
      };
      if (!response.ok || !data.reference) {
        throw new Error(data.detail || "Could not send your message.");
      }
      setTicketReference(data.reference);
      if (data.in_app && data.ticket_id) {
        setUnsentHumanMessage(response.status === 200 ? String(fields.description ?? "").trim() : "");
        setShowTicket(false);
        setHumanTicket(data.ticket_id);
      }
      if (response.status !== 200) toast.success("Message sent to support");
    } catch (error) {
      setTicketError(error instanceof Error ? error.message : "Could not send your message.");
    } finally {
      supportSending.current = false;
      setTicketBusy(false);
    }
  }

  return (
    <div className="hs-support" data-scope={scope} ref={widgetRef}>
      {greetingPage && !open && nudgePath === pathname && nudgePath !== null && messages.length === 0 && (
        <div className="hs-support-nudge" role="status" aria-label="Support suggestion">
          <button type="button" className="hs-support-nudge-dismiss" aria-label="Dismiss support suggestion" onClick={dismissNudge}>
            <X size={15} aria-hidden="true" />
          </button>
          <div className="hs-support-nudge-brand"><MessageCircle size={16} aria-hidden="true" /> Hookstride Support</div>
          <p>Hi! I&apos;m your Hookstride assistant.</p>
          <button type="button" className="hs-support-nudge-action" onClick={openSupport}>Do you need help?</button>
        </div>
      )}
      {open && (
        <section
          className="hs-support-panel"
          data-expanded={expanded}
          id="hs-support-panel"
          role="dialog"
          aria-label="Hookstride Support"
        >
          <header className="hs-support-header">
            <div>
              <strong>Hookstride Support</strong>
              <span>AI and human support</span>
            </div>
            <div className="hs-support-header-actions">
              {humanTicket === null && !showTicket && !showDestination && !showActions && (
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
                  <span className="hs-support-sr-only">{showHistory ? "Back" : "History"}</span>
                </button>
              )}
              {humanTicket === null && !showTicket &&
                !showDestination &&
                !showActions &&
                (conversation || messages.length > 0) && (
                  <button
                    type="button"
                    className="hs-support-new-chat"
                    onClick={startNewChat}
                    disabled={busy || ticketBusy || historyDeleting}
                    aria-label="New chat"
                    title="Start a new conversation"
                  >
                    <Plus size={15} aria-hidden="true" />
                    <span className="hs-support-sr-only">New chat</span>
                  </button>
                )}
              {humanTicket === null && !showTicket &&
                !showDestination &&
                !showActions &&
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
              <button type="button" onClick={() => setExpanded((value) => !value)} aria-label={expanded ? "Restore support size" : "Expand support"} title={expanded ? "Restore size" : "Expand"}>
                {expanded ? <Minimize2 size={16} /> : <Maximize2 size={16} />}
              </button>
              <button
                type="button"
                onClick={() => {
                  if (!credentialGuardRef.current) setOpen(false);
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
              onBack={() => { setUnsentHumanMessage(""); setHumanTicket(null); }}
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
                historyItems.length === 0 && (
                  <p>No previous conversations for this project.</p>
                )}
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
          ) : showProjectPicker ? (
            <SupportProjectPicker
              onGuardChange={setCredentialGuard}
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
          ) : showActions && (activeActionProject || projectId) ? (
            <SupportProjectActions
              projectId={(activeActionProject || projectId)!}
              initialAction={projectAction}
              suggestNetFromCom={suggestNetFromCom}
              onCredentialGuardChange={setCredentialGuard}
              onBack={() => {
                if (!credentialGuardRef.current) setShowActions(false);
              }}
            />
          ) : showDestination && (activeActionProject || projectId) ? (
            <SupportDestinationSetup
              projectId={(activeActionProject || projectId)!}
              onCredentialGuardChange={setCredentialGuard}
              onBack={() => {
                if (!credentialGuardRef.current) setShowDestination(false);
              }}
            />
          ) : showTicket ? (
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
                  <p>We&apos;ll review it and respond by email.</p>
                </div>
              ) : (
                <form
                  className="hs-support-ticket-form"
                  onSubmit={createTicket}
                  aria-busy={ticketBusy}
                >
                  <h3>Contact a person</h3>
                  <p>{inboxAvailable ? "Our team will reply here when available." : "Send us a message and our team can reply by email."}</p>
                  <p>
                    Describe the issue without including credentials, recovery
                    codes or event payloads.
                  </p>
                  {ticketContext && (
                    <label className="hs-support-checkbox">
                      <input type="checkbox" name="attach" defaultChecked />
                      <span>Attach this conversation for the support agent to review.</span>
                    </label>
                  )}
                  {!inboxAvailable && <label>
                    Reply email (required for visitors)
                    <input
                      name="email"
                      type="email"
                      maxLength={254}
                      placeholder="you@example.com"
                    />
                  </label>}
                  <label>
                    Your message
                    <textarea
                      name="description"
                      minLength={15}
                      maxLength={4000}
                      rows={5}
                      required
                      placeholder="Tell us what happened."
                    />
                  </label>
                  {ticketError && <p className="hs-support-form-error" role="alert">{ticketError}</p>}
                  <button
                    type="submit"
                    className="hs-support-primary"
                    disabled={ticketBusy}
                  >
                    {ticketBusy ? "Sending…" : "Send to support"}
                  </button>
                </form>
              )}
            </div>
          ) : (
            <>
              <div className="hs-support-messages" aria-live="polite">
                {messages.length === 0 && (
                  <div className="hs-support-empty">
                    <h3>How can we help?</h3>
                    <p className="hs-support-welcome">Hi! I can help with Hookstride, troubleshooting, billing, and connecting you with our team.</p>
                    <div className="hs-support-suggestions" aria-label="Suggested questions">
                      {["How do I get started?", "Why did my webhook fail?", "How does pricing work?", "Which integrations are supported?"].map((prompt) => (
                        <button type="button" key={prompt} disabled={busy || savedProjectStatus !== "ready" || Boolean(question.trim())} onClick={() => void sendQuestion(prompt)}>{prompt}</button>
                      ))}
                    </div>
                    <p className="hs-support-private-note">
                      Never share API keys, signing secrets or recovery codes.
                    </p>
                  </div>
                )}
                {messages.map((message, index) => (
                  <div
                    key={message.id}
                    className={"hs-support-message hs-support-" + message.role}
                  >
                    <span>
                      {message.role === "assistant" ? "Support" : "You"}
                    </span>
                    {message.role === "assistant" ? (
                      <div className="hs-support-bubble">
                        <SupportMarkdown
                          content={message.content || (busy ? "Thinking…" : "")}
                        />
                      </div>
                    ) : (
                      <p>{message.content}</p>
                    )}
                    {message.role === "assistant" && message.action && (
                      <div className="hs-support-quick-actions">
                        <button
                          type="button"
                          className="hs-support-primary"
                          onClick={() =>
                            openSuggestedAction(
                              message.action!,
                              messages
                                .slice(0, index)
                                .reverse()
                                .find((item) => item.role === "user")
                                ?.content || "",
                            )
                          }
                          disabled={
                            busy ||
                            ticketBusy ||
                            historyDeleting ||
                            actionOpening
                          }
                        >
                          {message.action === "destination"
                            ? "Review destination setup →"
                            : message.action === "destination_edit"
                              ? "Edit receiving endpoint →"
                              : message.action === "project_actions"
                                ? "Open project assistance →"
                                : message.action === "select_project"
                                  ? "Choose a project →"
                                  : "Contact a person →"}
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
                          <span>Helpful?</span>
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
                <div ref={bottom} />
              </div>
              {savedProjectStatus === "loading" && (
                <p role="status">Checking your saved project…</p>
              )}
              {savedProjectStatus === "error" && (
                <div role="alert">
                  Could not verify your saved project.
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
                  disabled={savedProjectStatus !== "ready"}
                  placeholder="Ask anything…"
                  onChange={(e) => setQuestion(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      e.currentTarget.form?.requestSubmit();
                    }
                  }}
                />
                <button
                  type="submit"
                  disabled={
                    busy ||
                    savedProjectStatus !== "ready" ||
                    question.trim().length < 1
                  }
                  aria-label="Send question"
                >
                  <ArrowUp size={19} />
                </button>
              </form>
              <div className="hs-support-quick-actions">
                <button type="button" disabled={busy || ticketBusy} onClick={() => setHumanTicket("")}>My support tickets{unreadSupport > 0 ? " (" + unreadSupport + " new)" : ""}</button>
                {projectId && (
                  <button
                    type="button"
                    disabled={actionOpening}
                    onClick={() => void openProjectActions()}
                  >
                    {actionOpening
                      ? "Checking project assistance…"
                      : "Project assistance"}
                  </button>
                )}
                {projectId && (
                  <button type="button" onClick={openDestinationForm}>
                    + Add destination
                  </button>
                )}
                <button
                  type="button"
                  className="hs-support-escalate"
                  onClick={openHumanTicket}
                >
                  Talk to a human
                </button>
              </div>
              <p className="hs-support-disclaimer">AI can make mistakes. Contact our team when needed.</p>
            </>
          )}
        </section>
      )}
      <button
        type="button"
        className="hs-support-toggle"
        aria-label={open ? "Close Hookstride Support" : "Open Hookstride Support"}
        aria-haspopup="dialog"
        aria-controls={open ? "hs-support-panel" : undefined}
        aria-expanded={open}
        onClick={() => {
          if (open) {
            if (!credentialGuardRef.current) setOpen(false);
          } else openSupport();
        }}
      >
        {open ? <X size={19} /> : <MessageCircle size={19} />}
        <span className="hs-support-sr-only">{open ? "Close" : "Support"}</span>
        {!open && unreadSupport > 0 && <span aria-label={unreadSupport + " tickets with new replies"} className="hs-support-unread">{unreadSupport > 99 ? "99+" : unreadSupport}</span>}
      </button>
    </div>
  );
}
