"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { OPS_API_ROUTES, opsFetchJson } from "./ops-api-client";
import {
  csvCell,
  formatWait,
  nowClock,
  nowIsoShort,
  numFmt,
} from "./ops-format";
import {
  INITIAL_AUDIT_LOG,
  INITIAL_FAILED_DELIVERIES,
  INITIAL_INCIDENTS,
  INITIAL_MAINTENANCE,
  INITIAL_REFUNDS,
  INITIAL_WORKSPACES,
  buildInitialThreads,
  buildPreviewSnapshot,
} from "./ops-preview-data";
import type { Tone } from "./ops-primitives";
import type {
  AuditCategory,
  AuditLogEntry,
  FailedDeliveryRow,
  IncidentRow,
  IncidentSeverity,
  IncidentStatus,
  MaintenanceRow,
  OpsOverviewSnapshot,
  OpsView,
  PeriodDays,
  RefundReviewRow,
  RefundStatus,
  SupportMessage,
  SupportThread,
  TicketPriority,
  TicketStatus,
  WorkspaceRow,
} from "./ops-types";

export interface OpsNavSection {
  group: string;
  items: Array<{ id: OpsView; label: string; badge: string; tone?: Tone }>;
}

export function useOpsState({
  operatorName = "You (Ops)",
  initialView = "overview",
  liveMode = false,
}: {
  operatorName?: string;
  initialView?: OpsView;
  liveMode?: boolean;
}) {
  const [view, setView] = useState<OpsView>(initialView);
  const [days, setDays] = useState<PeriodDays>(7);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [snapshot, setSnapshot] = useState<OpsOverviewSnapshot>(() =>
    buildPreviewSnapshot(7),
  );
  const [staleError, setStaleError] = useState<string | null>(null);

  // Domain states
  const [workspaces, setWorkspaces] =
    useState<WorkspaceRow[]>(INITIAL_WORKSPACES);
  const [selectedWsSlug, setSelectedWsSlug] = useState<string | null>(null);
  const [failedDeliveries] = useState<FailedDeliveryRow[]>(
    INITIAL_FAILED_DELIVERIES,
  );
  const [refunds, setRefunds] = useState<RefundReviewRow[]>(INITIAL_REFUNDS);
  const [threads, setThreads] = useState<SupportThread[]>(() =>
    buildInitialThreads(operatorName),
  );
  const [incidents, setIncidents] = useState<IncidentRow[]>(INITIAL_INCIDENTS);
  const [maintenances, setMaintenances] =
    useState<MaintenanceRow[]>(INITIAL_MAINTENANCE);
  const [auditLog, setAuditLog] = useState<AuditLogEntry[]>(INITIAL_AUDIT_LOG);

  // Filters
  const [wsSearch, setWsSearch] = useState("");
  const [wsPlan, setWsPlan] = useState<"all" | "free" | "flex" | "team">("all");
  const [wsStatus, setWsStatus] = useState<
    "all" | "active" | "near_limit" | "suspended"
  >("all");
  const [auditSearch, setAuditSearch] = useState("");
  const [auditCat, setAuditCat] = useState<"all" | AuditCategory>("all");
  const [refundNote, setRefundNote] = useState("");
  const [confirmRefundRef, setConfirmRefundRef] = useState<string | null>(null);

  // New incident / maintenance forms
  const [incTitle, setIncTitle] = useState("");
  const [incComponent, setIncComponent] = useState("Delivery pipeline");
  const [incSeverity, setIncSeverity] = useState<IncidentSeverity>("minor");
  const [incMessage, setIncMessage] = useState("");

  const [incUpdateDrafts, setIncUpdateDrafts] = useState<
    Record<string, { status: IncidentStatus; message: string }>
  >({});

  const [mntTitle, setMntTitle] = useState("");
  const [mntComponent, setMntComponent] = useState("Database");
  const [mntStart, setMntStart] = useState("2026-12-22T02:00");
  const [mntEnd, setMntEnd] = useState("2026-12-22T02:30");
  const [mntError, setMntError] = useState<string | null>(null);
  const [mntMessage, setMntMessage] = useState("");

  const [copiedId, setCopiedId] = useState<string | null>(null);

  const appendAudit = useCallback(
    (
      category: AuditCategory,
      action: string,
      target: string,
      reason: string,
    ) => {
      setAuditLog((prev) => [
        {
          id: `aud-${Date.now()}-${Math.floor(Math.random() * 999)}`,
          timestamp: nowIsoShort(),
          actor: operatorName,
          category,
          action,
          target,
          reason,
        },
        ...prev,
      ]);
    },
    [operatorName],
  );

  const refresh = useCallback(
    async (nextDays: PeriodDays = days) => {
      setDays(nextDays);
      if (!liveMode) {
        setStaleError(null);
        setSnapshot(buildPreviewSnapshot(nextDays));
        return;
      }
      try {
        const data = await opsFetchJson<OpsOverviewSnapshot>(
          OPS_API_ROUTES.overview(nextDays),
        );
        setSnapshot(data);
        setStaleError(null);
      } catch (err) {
        // Keep last good snapshot visible and surface stale warning.
        setStaleError(
          err instanceof Error
            ? err.message
            : "Refresh failed — showing last good snapshot.",
        );
      }
    },
    [days, liveMode],
  );

  useEffect(() => {
    if (!autoRefresh) return;
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") void refresh(days);
    }, 60_000);
    return () => window.clearInterval(id);
  }, [autoRefresh, days, refresh]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName;
      if (
        tag === "INPUT" ||
        tag === "SELECT" ||
        tag === "TEXTAREA" ||
        e.metaKey ||
        e.ctrlKey ||
        e.altKey
      )
        return;
      if (e.key === "r" || e.key === "R") void refresh(days);
      if (e.key === "Escape") setSelectedWsSlug(null);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [days, refresh]);

  // Derived metrics
  const handoffCount = useMemo(
    () => threads.filter((t) => t.status === "awaiting_human").length,
    [threads],
  );
  const openSupportCount = useMemo(
    () => threads.filter((t) => t.status !== "resolved").length,
    [threads],
  );
  const flaggedRefundCount = useMemo(
    () => refunds.filter((r) => r.status === "flagged").length,
    [refunds],
  );
  const activeIncidentCount = useMemo(
    () => incidents.filter((i) => i.status !== "resolved").length,
    [incidents],
  );
  const openFailedCount = useMemo(
    () => failedDeliveries.filter((f) => f.state === "failed").length,
    [failedDeliveries],
  );

  const backupAgeMin = snapshot.operations.backup.verified_at
    ? Math.max(
        0,
        Math.round(
          (Date.now() - Date.parse(snapshot.operations.backup.verified_at)) /
            60_000,
        ),
      )
    : null;
  const backupApproaching =
    snapshot.operations.backup.state === "verified" &&
    backupAgeMin != null &&
    backupAgeMin >= 120;

  const attentionItems = useMemo(() => {
    const items: Array<{
      tone: Tone;
      tag: string;
      msg: string;
      target: OpsView;
      cta: string;
    }> = [];
    if (activeIncidentCount > 0) {
      items.push({
        tone: "rose",
        tag: "Incident",
        msg: `${activeIncidentCount} active status incident${activeIncidentCount > 1 ? "s" : ""}.`,
        target: "incidents",
        cta: "Manage →",
      });
    }
    if (handoffCount > 0) {
      items.push({
        tone: "amber",
        tag: "Support",
        msg: `${handoffCount} conversation${handoffCount > 1 ? "s" : ""} waiting for human handoff.`,
        target: "support",
        cta: "Reply →",
      });
    }
    if (snapshot.operations.service.state !== "operational") {
      items.push({
        tone: "rose",
        tag: "Service",
        msg: `Health checks are ${snapshot.operations.service.state}.`,
        target: "system",
        cta: "Inspect →",
      });
    }
    if (
      snapshot.delivery.queue.oldest_due_seconds != null &&
      snapshot.delivery.queue.oldest_due_seconds >= 120
    ) {
      items.push({
        tone: "amber",
        tag: "Queue",
        msg: `Oldest ready delivery waiting ${formatWait(snapshot.delivery.queue.oldest_due_seconds)}.`,
        target: "delivery",
        cta: "Inspect →",
      });
    }
    if (snapshot.delivery.queue.expired > 0) {
      items.push({
        tone: "rose",
        tag: "Leases",
        msg: `${numFmt.format(snapshot.delivery.queue.expired)} in-progress deliveries have expired leases.`,
        target: "delivery",
        cta: "Inspect →",
      });
    }
    if (openFailedCount > 0) {
      items.push({
        tone: "amber",
        tag: "DLQ",
        msg: `${openFailedCount} permanently failed deliveries logged (read-only diagnostics).`,
        target: "delivery",
        cta: "Inspect →",
      });
    }
    if (snapshot.operations.backup.state !== "verified") {
      items.push({
        tone: "rose",
        tag: "Backup",
        msg: `Verification state: ${snapshot.operations.backup.state}.`,
        target: "system",
        cta: "Inspect →",
      });
    } else if (backupApproaching) {
      items.push({
        tone: "amber",
        tag: "Backup",
        msg: `Last verified backup is ${backupAgeMin} min old (overdue at 180 min).`,
        target: "system",
        cta: "Inspect →",
      });
    }
    if (flaggedRefundCount > 0) {
      items.push({
        tone: "rose",
        tag: "Billing",
        msg: `${flaggedRefundCount} refund${flaggedRefundCount > 1 ? "s" : ""} flagged for review.`,
        target: "billing",
        cta: "Review →",
      });
    }
    return items;
  }, [
    activeIncidentCount,
    handoffCount,
    openFailedCount,
    snapshot.operations.backup,
    backupAgeMin,
    backupApproaching,
    flaggedRefundCount,
  ]);

  const filteredWorkspaces = useMemo(() => {
    const q = wsSearch.trim().toLowerCase();
    return workspaces.filter((w) => {
      if (wsPlan !== "all" && w.plan !== wsPlan) return false;
      if (wsStatus !== "all" && w.status !== wsStatus) return false;
      if (q && !`${w.name} ${w.slug} ${w.owner}`.toLowerCase().includes(q))
        return false;
      return true;
    });
  }, [workspaces, wsSearch, wsPlan, wsStatus]);

  const filteredAudit = useMemo(() => {
    const q = auditSearch.trim().toLowerCase();
    return auditLog.filter((entry) => {
      if (auditCat !== "all" && entry.category !== auditCat) return false;
      if (
        q &&
        !`${entry.action} ${entry.target} ${entry.reason} ${entry.actor}`
          .toLowerCase()
          .includes(q)
      )
        return false;
      return true;
    });
  }, [auditLog, auditSearch, auditCat]);

  const selectedWorkspace =
    workspaces.find((w) => w.slug === selectedWsSlug) ?? null;

  // CSV export (delivery trends on most views, audit trail on Audit view)
  const exportCsv = () => {
    let filename = `hookstride-ops-delivery-${snapshot.days}d-${snapshot.as_of.slice(0, 10)}.csv`;
    let rows: unknown[][];
    if (view === "audit") {
      filename = `hookstride-ops-audit-${snapshot.as_of.slice(0, 10)}.csv`;
      rows = [
        ["timestamp", "actor", "category", "action", "target", "reason"],
        ...filteredAudit.map((a) => [
          a.timestamp,
          a.actor,
          a.category,
          a.action,
          a.target,
          a.reason,
        ]),
      ];
    } else if (view === "workspaces") {
      filename = `hookstride-ops-workspaces-${snapshot.as_of.slice(0, 10)}.csv`;
      rows = [
        [
          "name",
          "slug",
          "owner",
          "plan",
          "accepted",
          "quota",
          "flex_credits",
          "status",
        ],
        ...filteredWorkspaces.map((w) => [
          w.name,
          w.slug,
          w.owner,
          w.plan,
          w.accepted,
          w.quota,
          w.flexCredits,
          w.status,
        ]),
      ];
    } else if (view === "billing") {
      filename = `hookstride-ops-refunds-${snapshot.as_of.slice(0, 10)}.csv`;
      rows = [
        ["workspace", "reference", "amount_ghs", "reason", "status", "note"],
        ...refunds.map((r) => [
          r.ws,
          r.ref,
          (r.amount / 100).toFixed(2),
          r.reason,
          r.status,
          r.note ?? "",
        ]),
      ];
    } else {
      rows = [
        [
          "date_utc",
          "accepted",
          "delivered",
          "permanently_failed",
          "recovered_after_retry",
        ],
        ...snapshot.delivery.daily.map((r) => [
          r.date,
          r.accepted,
          r.delivered,
          r.failed,
          r.recovered,
        ]),
      ];
    }
    const csv = rows.map((r) => r.map(csvCell).join(",")).join("\r\n") + "\r\n";
    const url = URL.createObjectURL(
      new Blob([csv], { type: "text/csv;charset=utf-8" }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  // === Handlers ===
  const handleClaimThread = (id: string) => {
    setThreads((prev) =>
      prev.map((t) =>
        t.id === id
          ? {
              ...t,
              assignedTo: operatorName,
              status: t.status === "awaiting_human" ? "open" : t.status,
              unread: false,
              messages: [
                ...t.messages,
                {
                  id: `sys-${Date.now()}`,
                  sender: "system",
                  time: nowClock(),
                  body: `${operatorName} joined · Customer widget header updated`,
                },
              ],
            }
          : t,
      ),
    );
    appendAudit(
      "support",
      "thread.claimed",
      id,
      "Operator claimed handoff conversation",
    );
  };

  const handleSendMessage = (
    id: string,
    body: string,
    isNote: boolean,
    emailIfOffline: boolean,
  ) => {
    setThreads((prev) =>
      prev.map((t) => {
        if (t.id !== id) return t;
        const added: SupportMessage[] = [];
        if (isNote) {
          added.push({
            id: `note-${Date.now()}`,
            sender: "note",
            name: operatorName,
            time: nowClock(),
            body,
          });
          return {
            ...t,
            unread: false,
            age: "now",
            messages: [...t.messages, ...added],
          };
        }
        const assignedTo = t.assignedTo ?? operatorName;
        if (!t.assignedTo) {
          added.push({
            id: `sys-join-${Date.now()}`,
            sender: "system",
            time: nowClock(),
            body: `${operatorName} joined · Customer widget header updated`,
          });
        }
        added.push({
          id: `msg-${Date.now()}`,
          sender: "agent",
          name: operatorName,
          time: nowClock(),
          body,
        });
        if (!t.userOnline && emailIfOffline) {
          added.push({
            id: `sys-mail-${Date.now()}`,
            sender: "system",
            time: nowClock(),
            body: `Email notification queued for ${t.userEmail}`,
          });
        }
        return {
          ...t,
          assignedTo,
          status: "waiting_on_user",
          unread: false,
          age: "now",
          messages: [...t.messages, ...added],
        };
      }),
    );
    appendAudit(
      "support",
      isNote ? "thread.note_added" : "thread.replied",
      id,
      isNote ? "Added private operator note" : "Sent reply to customer",
    );
  };

  const handleChangePriority = (id: string, priority: TicketPriority) => {
    setThreads((prev) =>
      prev.map((t) =>
        t.id === id
          ? {
              ...t,
              priority,
              messages: [
                ...t.messages,
                {
                  id: `sys-${Date.now()}`,
                  sender: "system",
                  time: nowClock(),
                  body: `Priority updated to ${priority}`,
                },
              ],
            }
          : t,
      ),
    );
    appendAudit(
      "support",
      "thread.priority_changed",
      id,
      `Priority set to ${priority}`,
    );
  };

  const handleToggleResolve = (id: string) => {
    let nextState: TicketStatus = "resolved";
    setThreads((prev) =>
      prev.map((t) => {
        if (t.id !== id) return t;
        nextState = t.status === "resolved" ? "open" : "resolved";
        return {
          ...t,
          status: nextState,
          messages: [
            ...t.messages,
            {
              id: `sys-${Date.now()}`,
              sender: "system",
              time: nowClock(),
              body:
                nextState === "resolved"
                  ? "Conversation marked resolved"
                  : "Conversation reopened",
            },
          ],
        };
      }),
    );
    appendAudit(
      "support",
      `thread.${nextState}`,
      id,
      nextState === "resolved" ? "Marked resolved" : "Reopened thread",
    );
  };

  const handleRefundDecision = (ref: string, status: RefundStatus) => {
    const note = refundNote.trim() || `Marked ${status} from ops console`;
    setRefunds((prev) =>
      prev.map((r) =>
        r.ref === ref ? { ...r, status, note, updatedAt: nowClock() } : r,
      ),
    );
    appendAudit("billing", `refund.${status}`, ref, note);
    setRefundNote("");
  };

  const handleCopyEventId = (eventId: string) => {
    if (typeof navigator !== "undefined" && navigator.clipboard) {
      void navigator.clipboard.writeText(eventId);
    }
    setCopiedId(eventId);
    window.setTimeout(
      () => setCopiedId((prev) => (prev === eventId ? null : prev)),
      1500,
    );
  };

  const handleToggleWsSuspend = (slug: string, reason: string) => {
    let action = "workspace.suspended";
    setWorkspaces((prev) =>
      prev.map((w) => {
        if (w.slug !== slug) return w;
        const restoring = w.status === "suspended";
        action = restoring ? "workspace.restored" : "workspace.suspended";
        return { ...w, status: restoring ? "active" : "suspended" };
      }),
    );
    appendAudit("workspace", action, slug, reason);
  };

  const handleGrantCredits = (slug: string, amount: number, reason: string) => {
    setWorkspaces((prev) =>
      prev.map((w) =>
        w.slug === slug ? { ...w, flexCredits: w.flexCredits + amount } : w,
      ),
    );
    appendAudit(
      "workspace",
      "workspace.credits_granted",
      slug,
      `+${numFmt.format(amount)} Flex credits — ${reason}`,
    );
  };

  const handleOverrideQuota = (
    slug: string,
    newQuota: number,
    reason: string,
  ) => {
    setWorkspaces((prev) =>
      prev.map((w) =>
        w.slug === slug
          ? {
              ...w,
              quota: newQuota,
              status:
                w.status === "suspended"
                  ? "suspended"
                  : w.accepted / newQuota >= 0.9
                    ? "near_limit"
                    : "active",
            }
          : w,
      ),
    );
    appendAudit(
      "workspace",
      "workspace.quota_override",
      slug,
      `Quota set to ${numFmt.format(newQuota)} — ${reason}`,
    );
  };

  const handleToggleDestPause = (
    slug: string,
    destId: string,
    reason: string,
  ) => {
    let action = "destination.paused";
    setWorkspaces((prev) =>
      prev.map((w) => {
        if (w.slug !== slug) return w;
        return {
          ...w,
          destinations: w.destinations.map((d) => {
            if (d.id !== destId) return d;
            const resuming = d.status === "paused";
            action = resuming ? "destination.resumed" : "destination.paused";
            return { ...d, status: resuming ? "active" : "paused" };
          }),
        };
      }),
    );
    appendAudit("delivery", action, `${slug}/${destId}`, reason);
  };

  const handleCreateIncident = (e: React.FormEvent) => {
    e.preventDefault();
    if (!incTitle.trim() || !incMessage.trim()) return;
    const id = `INC-${205 + incidents.length}`;
    const ts = nowIsoShort();
    setIncidents((prev) => [
      {
        id,
        title: incTitle.trim(),
        severity: incSeverity,
        status: "investigating",
        source: "ops_console",
        component: incComponent,
        publishedToStatusPage: true,
        startedAt: ts,
        updates: [
          {
            id: `iu-${Date.now()}`,
            status: "investigating",
            message: incMessage.trim(),
            time: ts,
            actor: operatorName,
          },
        ],
      },
      ...prev,
    ]);
    appendAudit(
      "incident",
      "incident.created",
      id,
      `${incSeverity.toUpperCase()}: ${incTitle.trim()}`,
    );
    setIncTitle("");
    setIncMessage("");
  };

  const handleResolveIncident = (id: string) => {
    const ts = nowIsoShort();
    setIncidents((prev) =>
      prev.map((inc) =>
        inc.id === id
          ? {
              ...inc,
              status: "resolved",
              updates: [
                ...inc.updates,
                {
                  id: `iu-${Date.now()}`,
                  status: "resolved",
                  message: "Issue mitigated and services verified healthy.",
                  time: ts,
                  actor: operatorName,
                },
              ],
            }
          : inc,
      ),
    );
    appendAudit(
      "incident",
      "incident.resolved",
      id,
      "Resolved and updated public status banner",
    );
  };

  const handleAddIncidentUpdate = (id: string) => {
    const entry = incUpdateDrafts[id];
    if (!entry || !entry.message.trim()) return;
    const ts = nowIsoShort();
    setIncidents((prev) =>
      prev.map((inc) =>
        inc.id === id
          ? {
              ...inc,
              status: entry.status,
              updates: [
                ...inc.updates,
                {
                  id: `iu-${Date.now()}`,
                  status: entry.status,
                  message: entry.message.trim(),
                  time: ts,
                  actor: operatorName,
                },
              ],
            }
          : inc,
      ),
    );
    appendAudit(
      "incident",
      "incident.updated",
      id,
      `${entry.status}: ${entry.message.trim()}`,
    );
    setIncUpdateDrafts((prev) => ({
      ...prev,
      [id]: { status: entry.status, message: "" },
    }));
  };

  const handleCreateMaintenance = (e: React.FormEvent) => {
    e.preventDefault();
    if (!mntTitle.trim() || !mntMessage.trim()) return;
    const startMs = Date.parse(mntStart + ":00Z");
    const endMs = Date.parse(mntEnd + ":00Z");
    if (Number.isNaN(startMs) || Number.isNaN(endMs) || endMs <= startMs) {
      setMntError("End time must be after the start time.");
      return;
    }
    setMntError(null);
    const fmtStart = `${mntStart.replace("T", " ")}Z`;
    const fmtEnd = `${mntEnd.replace("T", " ")}Z`;
    const id = `MNT-${19 + maintenances.length}`;
    setMaintenances((prev) => [
      {
        id,
        title: mntTitle.trim(),
        component: mntComponent,
        windowStart: fmtStart,
        windowEnd: fmtEnd,
        message: mntMessage.trim(),
        status: "scheduled",
      },
      ...prev,
    ]);
    appendAudit(
      "maintenance",
      "maintenance.published",
      id,
      `${mntTitle.trim()} (${fmtStart} – ${fmtEnd})`,
    );
    setMntTitle("");
    setMntMessage("");
  };

  const handleCompleteMaintenance = (id: string) => {
    setMaintenances((prev) =>
      prev.map((m) => (m.id === id ? { ...m, status: "completed" } : m)),
    );
    appendAudit(
      "maintenance",
      "maintenance.completed",
      id,
      "Marked maintenance window completed",
    );
  };

  const navItems: Array<{
    group: string;
    items: Array<{ id: OpsView; label: string; badge: string; tone?: Tone }>;
  }> = [
    {
      group: "Platform",
      items: [
        {
          id: "overview",
          label: "Overview",
          badge: String(attentionItems.length),
          tone: attentionItems.length ? "amber" : undefined,
        },
        {
          id: "delivery",
          label: "Delivery & Polling",
          badge: String(openFailedCount),
          tone: openFailedCount ? "amber" : undefined,
        },
        {
          id: "workspaces",
          label: "Workspaces & Tenants",
          badge: String(workspaces.length),
        },
      ],
    },
    {
      group: "Revenue & Care",
      items: [
        {
          id: "billing",
          label: "Billing & Refunds",
          badge: String(flaggedRefundCount),
          tone: flaggedRefundCount ? "rose" : undefined,
        },
        {
          id: "support",
          label: "Support Inbox",
          badge: String(handoffCount || openSupportCount),
          tone: handoffCount ? "amber" : undefined,
        },
      ],
    },
    {
      group: "Infrastructure",
      items: [
        {
          id: "incidents",
          label: "Incidents & Status",
          badge: String(activeIncidentCount),
          tone: activeIncidentCount ? "rose" : undefined,
        },
        { id: "audit", label: "Audit Log", badge: String(auditLog.length) },
        {
          id: "system",
          label: "Service & Backups",
          badge: `${Object.values(snapshot.operations.service.checks).filter(Boolean).length + (snapshot.operations.backup.state === "verified" ? 1 : 0)}/4`,
        },
      ],
    },
  ];

  const maxAccepted = Math.max(
    1,
    ...snapshot.delivery.daily.map((r) => r.accepted),
  );
  const { operations } = snapshot;
  const globalHealthOk =
    operations.service.state === "operational" &&
    !backupApproaching &&
    activeIncidentCount === 0;

  return {
    view,
    setView,
    days,
    autoRefresh,
    setAutoRefresh,
    sidebarOpen,
    setSidebarOpen,
    snapshot,
    staleError,
    operations,
    refresh,
    exportCsv,
    navItems,
    globalHealthOk,
    activeIncidentCount,
    backupAgeMin,
    backupApproaching,
    attentionItems,
    openFailedCount,
    openSupportCount,
    handoffCount,
    flaggedRefundCount,
    maxAccepted,
    failedDeliveries,
    copiedId,
    handleCopyEventId,
    filteredWorkspaces,
    wsSearch,
    setWsSearch,
    wsPlan,
    setWsPlan,
    wsStatus,
    setWsStatus,
    setSelectedWsSlug,
    selectedWorkspace,
    refunds,
    refundNote,
    setRefundNote,
    confirmRefundRef,
    setConfirmRefundRef,
    handleRefundDecision,
    threads,
    setThreads,
    handleClaimThread,
    handleSendMessage,
    handleChangePriority,
    handleToggleResolve,
    incidents,
    maintenances,
    incTitle,
    setIncTitle,
    incComponent,
    setIncComponent,
    incSeverity,
    setIncSeverity,
    incMessage,
    setIncMessage,
    incUpdateDrafts,
    setIncUpdateDrafts,
    handleCreateIncident,
    handleAddIncidentUpdate,
    handleResolveIncident,
    mntTitle,
    setMntTitle,
    mntComponent,
    setMntComponent,
    mntStart,
    setMntStart,
    mntEnd,
    setMntEnd,
    mntError,
    setMntError,
    mntMessage,
    setMntMessage,
    handleCreateMaintenance,
    handleCompleteMaintenance,
    filteredAudit,
    auditSearch,
    setAuditSearch,
    auditCat,
    setAuditCat,
    handleToggleWsSuspend,
    handleGrantCredits,
    handleOverrideQuota,
    handleToggleDestPause,
  };
}
