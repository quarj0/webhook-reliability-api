import type {
  AuditLogEntry,
  DailyDeliveryStat,
  ExpiringPassRow,
  FailedDeliveryRow,
  IncidentRow,
  MaintenanceRow,
  OpsOverviewSnapshot,
  PeriodDays,
  PollingStreamRow,
  RefundReviewRow,
  SupportThread,
  WorkspaceRow,
} from "./ops-types";

export function buildPreviewSnapshot(days: PeriodDays): OpsOverviewSnapshot {
  const scale = days === 1 ? 1 : days === 7 ? 7 : 30;
  const now = new Date();
  const dailyCount = days === 1 ? 1 : days === 7 ? 7 : 14;
  const daily: DailyDeliveryStat[] = Array.from(
    { length: dailyCount },
    (_, i) => {
      const d = new Date(now.getTime() - (dailyCount - 1 - i) * 86_400_000);
      const accepted =
        42_000 + Math.round(Math.sin(i * 1.1) * 9_000) + i * 1_100;
      const failed = 14 + (i % 5) * 6;
      const delivered = accepted - failed - 8;
      return {
        date: d.toISOString().slice(0, 10),
        accepted,
        delivered,
        failed,
        recovered: 48 + (i % 4) * 19,
      };
    },
  );
  const accepted = daily.reduce((sum, r) => sum + r.accepted, 0);
  const delivered = daily.reduce((sum, r) => sum + r.delivered, 0);
  const failed = daily.reduce((sum, r) => sum + r.failed, 0);
  const recovered = daily.reduce((sum, r) => sum + r.recovered, 0);

  return {
    days,
    start: `${daily[0].date}T00:00:00Z`,
    as_of: now.toISOString(),
    retention_days: 90,
    test_workspaces_excluded: 11,
    delivery: {
      accepted,
      delivered,
      failed,
      recovered,
      waiting: 14,
      success_rate: Number(
        ((delivered / Math.max(1, delivered + failed)) * 100).toFixed(2),
      ),
      queue: {
        due: 9,
        scheduled: 5,
        delivering: 3,
        expired: 0,
        oldest_due_seconds: 148,
      },
      daily,
    },
    growth: {
      signups: 14 * scale,
      new_workspaces: 6 * scale,
      active_workspaces: 38 + Math.min(20, scale),
      activated_workspaces: 4 * scale,
    },
    billing: {
      charges_minor: 148_500 * Math.ceil(scale / 3),
      refunds_minor: 24_900,
      refunds_for_review: 2,
      team_expiring: 3,
      flex_remaining: 1_842_500,
    },
    support: { open: 4, urgent: 1 },
    operations: {
      service: {
        state: "operational",
        checks: { database: true, cache: true, delivery_pipeline: true },
      },
      backup: {
        state: "verified",
        verified_at: new Date(now.getTime() - 42 * 60_000).toISOString(),
      },
    },
  };
}

export const PREVIEW_POLLING: PollingStreamRow[] = [
  {
    ws: "Acme Payments / Checkout",
    group: "erp-sync",
    backlog: 0,
    oldestSec: null,
    floor: "1",
    health: "Healthy",
  },
  {
    ws: "Kora Retail / Orders",
    group: "warehouse-pull",
    backlog: 42,
    oldestSec: 94,
    floor: "1,024",
    health: "Healthy",
  },
  {
    ws: "Volta Logistics / Dispatch",
    group: "fleet-consumer",
    backlog: 318,
    oldestSec: 1240,
    floor: "840",
    health: "Lagging",
  },
  {
    ws: "Cedar Health / Billing",
    group: "ledger-v2",
    backlog: 0,
    oldestSec: null,
    floor: "5,112",
    health: "Gap risk",
  },
];

export const INITIAL_FAILED_DELIVERIES: FailedDeliveryRow[] = [
  {
    eventId: "evt_01JFX9K2M8",
    ws: "Volta Logistics",
    slug: "volta-logistics",
    destination: "https://api.voltalogistics.io/webhooks/dispatch",
    transport: "http",
    eventType: "dispatch.updated",
    statusCode: 502,
    attempts: 6,
    lastError: "Bad Gateway from upstream nginx",
    failedAt: "14m ago",
    state: "failed",
  },
  {
    eventId: "evt_01JFX8P4R1",
    ws: "Kora Retail",
    slug: "kora-retail",
    destination: "https://erp.koraretail.co/hooks/order-paid",
    transport: "http",
    eventType: "order.paid",
    statusCode: 504,
    attempts: 6,
    lastError: "Timeout after 10,000ms",
    failedAt: "39m ago",
    state: "failed",
  },
  {
    eventId: "evt_01JFX7Q9T3",
    ws: "PayBridge GH",
    slug: "paybridge-gh",
    destination: "https://hooks.paybridge.gh/settlements",
    transport: "http",
    eventType: "settlement.failed",
    statusCode: 410,
    attempts: 6,
    lastError: "Endpoint returned HTTP 410 Gone",
    failedAt: "2h ago",
    state: "failed",
  },
];

export const INITIAL_WORKSPACES: WorkspaceRow[] = [
  {
    name: "Acme Payments Ltd",
    slug: "acme-payments",
    owner: "kwame@acme-corp.io",
    plan: "team",
    accepted: 184_200,
    quota: 250_000,
    flexCredits: 0,
    dest: "3 HTTP / 1 Poll",
    status: "active",
    projects: ["Checkout", "Subscriptions"],
    destinations: [
      {
        id: "dst_acme_1",
        label: "api.acme-corp.io/hooks",
        transport: "http",
        status: "active",
      },
      {
        id: "dst_acme_2",
        label: "erp-sync (poll)",
        transport: "polling",
        status: "active",
      },
    ],
  },
  {
    name: "Kora Retail",
    slug: "kora-retail",
    owner: "ops@koraretail.co",
    plan: "team",
    accepted: 238_900,
    quota: 250_000,
    flexCredits: 0,
    dest: "6 HTTP / 2 Poll",
    status: "near_limit",
    projects: ["Orders", "Inventory"],
    destinations: [
      {
        id: "dst_kora_1",
        label: "erp.koraretail.co/hooks/order-paid",
        transport: "http",
        status: "active",
      },
      {
        id: "dst_kora_2",
        label: "warehouse-pull (poll)",
        transport: "polling",
        status: "active",
      },
    ],
  },
  {
    name: "Volta Logistics",
    slug: "volta-logistics",
    owner: "dev@voltalogistics.io",
    plan: "flex",
    accepted: 41_200,
    quota: 100_000,
    flexCredits: 58_800,
    dest: "2 HTTP / 1 Poll",
    status: "active",
    projects: ["Dispatch"],
    destinations: [
      {
        id: "dst_volta_1",
        label: "api.voltalogistics.io/webhooks/dispatch",
        transport: "http",
        status: "active",
      },
      {
        id: "dst_volta_2",
        label: "fleet-consumer (poll)",
        transport: "polling",
        status: "active",
      },
    ],
  },
  {
    name: "PayBridge GH",
    slug: "paybridge-gh",
    owner: "eng@paybridge.gh",
    plan: "flex",
    accepted: 9_400,
    quota: 25_000,
    flexCredits: 15_600,
    dest: "4 HTTP",
    status: "active",
    projects: ["Settlements"],
    destinations: [
      {
        id: "dst_pb_1",
        label: "hooks.paybridge.gh/settlements",
        transport: "http",
        status: "active",
      },
    ],
  },
  {
    name: "Cedar Health",
    slug: "cedar-health",
    owner: "it@cedarhealth.org",
    plan: "free",
    accepted: 47_800,
    quota: 50_000,
    flexCredits: 0,
    dest: "2 HTTP / 1 Poll",
    status: "near_limit",
    projects: ["Billing"],
    destinations: [
      {
        id: "dst_cedar_1",
        label: "ledger-v2 (poll)",
        transport: "polling",
        status: "active",
      },
    ],
  },
  {
    name: "Sandbox Test Co",
    slug: "sandbox-co",
    owner: "demo@example.com",
    plan: "free",
    accepted: 0,
    quota: 50_000,
    flexCredits: 0,
    dest: "1 HTTP",
    status: "suspended",
    projects: ["Sandbox"],
    destinations: [
      {
        id: "dst_sb_1",
        label: "example.com/webhook",
        transport: "http",
        status: "paused",
      },
    ],
  },
];

export const INITIAL_REFUNDS: RefundReviewRow[] = [
  {
    ws: "Cedar Health",
    ref: "PSK_REF_992014",
    amount: 16_990,
    reason: "Duplicate checkout",
    status: "flagged",
  },
  {
    ws: "PayBridge GH",
    ref: "PSK_REF_991842",
    amount: 7_910,
    reason: "Chargeback inquiry",
    status: "flagged",
  },
];

export const PREVIEW_EXPIRING: ExpiringPassRow[] = [
  { ws: "Kora Retail", expires: "2026-12-20", ev24h: 34_200, risk: "High" },
  {
    ws: "Acme Payments Ltd",
    expires: "2026-12-22",
    ev24h: 26_300,
    risk: "Low",
  },
  {
    ws: "Bantama Express",
    expires: "2026-12-24",
    ev24h: 1_900,
    risk: "Medium",
  },
];

export const INITIAL_INCIDENTS: IncidentRow[] = [
  {
    id: "INC-204",
    title: "Elevated retry latency on EU outbound workers",
    severity: "minor",
    status: "resolved",
    source: "betterstack",
    component: "Delivery pipeline",
    publishedToStatusPage: true,
    startedAt: "2026-12-16 14:20Z",
    updates: [
      {
        id: "iu-1",
        status: "investigating",
        message:
          "Automated uptime alert detected elevated latency from Better Stack.",
        time: "2026-12-16 14:22Z",
        actor: "Better Stack",
      },
      {
        id: "iu-2",
        status: "resolved",
        message: "Latency recovered below threshold; incident auto-resolved.",
        time: "2026-12-16 15:05Z",
        actor: "Better Stack",
      },
    ],
  },
];

export const INITIAL_MAINTENANCE: MaintenanceRow[] = [
  {
    id: "MNT-18",
    title: "PostgreSQL minor version upgrade",
    component: "Database",
    windowStart: "2026-12-21 02:00Z",
    windowEnd: "2026-12-21 02:30Z",
    message:
      "Brief control-plane read-only window while primary restarts. Webhook ingestion stays buffered.",
    status: "scheduled",
  },
];

export const INITIAL_AUDIT_LOG: AuditLogEntry[] = [
  {
    id: "aud-103",
    timestamp: "2026-12-18 07:38:11Z",
    actor: "You (Ops)",
    category: "support",
    action: "thread.claimed",
    target: "HS-4804 (Cedar Health)",
    reason: "Investigating polling retention floor gap",
  },
  {
    id: "aud-102",
    timestamp: "2026-12-17 18:12:04Z",
    actor: "You (Ops)",
    category: "workspace",
    action: "workspace.suspended",
    target: "sandbox-co",
    reason: "Repeated invalid webhook test loops",
  },
  {
    id: "aud-101",
    timestamp: "2026-12-16 15:05:49Z",
    actor: "Better Stack",
    category: "incident",
    action: "incident.resolved",
    target: "INC-204",
    reason: "Latency recovered below threshold",
  },
];

export const CANNED_REPLIES: Array<{ label: string; text: string }> = [
  {
    label: "Checking lag",
    text: "I'm looking at your consumer group lag right now and will share what I see shortly.",
  },
  {
    label: "Invoice sent",
    text: "I've sent the GHS VAT invoice to your workspace billing email. Let me know if it needs edits.",
  },
  {
    label: "Safe rotation",
    text: "Issue a replacement credential, switch your worker over, then revoke the old one with zero downtime.",
  },
  {
    label: "Event ID",
    text: "Could you share one affected event ID so I can pull the exact delivery attempt trace?",
  },
];

export function buildInitialThreads(operatorName: string): SupportThread[] {
  return [
    {
      id: "HS-4812",
      ws: "Volta Logistics",
      slug: "volta-logistics",
      plan: "flex",
      quotaPct: 41,
      flexRemaining: 58_800,
      userName: "Ama Boateng",
      userEmail: "dev@voltalogistics.io",
      userOnline: true,
      subject: "Consumer group lag spike after deploy",
      priority: "urgent",
      status: "awaiting_human",
      assignedTo: null,
      unread: true,
      age: "12m",
      recentContext: [
        {
          label: "fleet-consumer",
          detail: "318 backlog · oldest unack 20m 40s",
          tone: "amber",
        },
        {
          label: "evt_01JFX9K2...",
          detail: "dispatch.updated · HTTP 502 retry #6",
          tone: "rose",
        },
      ],
      messages: [
        {
          id: "m1",
          sender: "bot",
          name: "Hookstride Assistant",
          time: "07:40 AM",
          body: "Hi Ama! I can help troubleshoot webhook deliveries, polling streams, or billing. What are you running into?",
        },
        {
          id: "m2",
          sender: "user",
          name: "Ama Boateng",
          time: "07:41 AM",
          body: "Our fleet-consumer polling group suddenly jumped to 300+ backlog after we rotated our worker deploy. Can I talk to a person?",
        },
        {
          id: "m3",
          sender: "bot",
          name: "Hookstride Assistant",
          time: "07:41 AM",
          body: "I see 318 unacknowledged items on fleet-consumer (oldest 20m 40s). I'll hand this thread over to an engineer with your workspace context attached.",
        },
        {
          id: "m4",
          sender: "system",
          time: "07:41 AM",
          body: "Handoff requested · Workspace context attached automatically",
        },
      ],
    },
    {
      id: "HS-4809",
      ws: "Kora Retail",
      slug: "kora-retail",
      plan: "team",
      quotaPct: 96,
      flexRemaining: 0,
      userName: "Kojo Mensah",
      userEmail: "ops@koraretail.co",
      userOnline: false,
      subject: "Need GHS VAT invoice for Nov Team renewal",
      priority: "high",
      status: "awaiting_human",
      assignedTo: null,
      unread: true,
      age: "2h",
      recentContext: [
        {
          label: "Team pass",
          detail: "Expires 2026-12-20 · High renewal risk",
          tone: "amber",
        },
        { label: "Quota", detail: "96% of 250,000 events used", tone: "rose" },
      ],
      messages: [
        {
          id: "m5",
          sender: "user",
          name: "Kojo Mensah",
          time: "05:54 AM",
          body: "Our finance team needs a PDF VAT invoice for the November Team pass charge before they approve renewal this weekend.",
        },
        {
          id: "m6",
          sender: "bot",
          name: "Hookstride Assistant",
          time: "05:54 AM",
          body: "I've flagged this billing request for a human operator so they can issue the invoice and follow up by email.",
        },
        {
          id: "m7",
          sender: "system",
          time: "05:54 AM",
          body: "Handoff requested · User is offline (reply will queue email notification)",
        },
      ],
    },
    {
      id: "HS-4804",
      ws: "Cedar Health",
      slug: "cedar-health",
      plan: "free",
      quotaPct: 95,
      flexRemaining: 0,
      userName: "Dr. Esi Tetteh",
      userEmail: "it@cedarhealth.org",
      userOnline: false,
      subject: "Polling retention gap recovery",
      priority: "normal",
      status: "open",
      assignedTo: operatorName,
      unread: false,
      age: "1d",
      recentContext: [
        {
          label: "ledger-v2",
          detail: "Retention floor 5,112 · Gap risk",
          tone: "rose",
        },
        {
          label: "Refund flag",
          detail: "PSK_REF_992014 · GHS 169.90",
          tone: "amber",
        },
      ],
      messages: [
        {
          id: "m8",
          sender: "user",
          name: "Dr. Esi Tetteh",
          time: "Yesterday",
          body: "Our consumer was paused over the weekend and we saw a gap warning when it resumed. Did we lose any billing events?",
        },
        {
          id: "m9",
          sender: "agent",
          name: operatorName,
          time: "Yesterday",
          body: "Hi Esi — the retention floor moved to position 5,112 while the worker was offline. Any events before that can still be replayed from your dashboard event log.",
        },
        {
          id: "m10",
          sender: "note",
          name: operatorName,
          time: "Yesterday",
          body: "Check whether they also want us to review duplicate checkout refund PSK_REF_992014 before upgrading to Flex.",
        },
      ],
    },
    {
      id: "HS-4798",
      ws: "Acme Payments Ltd",
      slug: "acme-payments",
      plan: "team",
      quotaPct: 74,
      flexRemaining: 0,
      userName: "Kwame Osei",
      userEmail: "kwame@acme-corp.io",
      userOnline: false,
      subject: "Secondary signing secret rotation window",
      priority: "normal",
      status: "waiting_on_user",
      assignedTo: operatorName,
      unread: false,
      age: "2d",
      recentContext: [
        { label: "erp-sync", detail: "Healthy · 0 backlog", tone: "emerald" },
        { label: "Team pass", detail: "Expires 2026-12-22", tone: "indigo" },
      ],
      messages: [
        {
          id: "m11",
          sender: "user",
          name: "Kwame Osei",
          time: "2d ago",
          body: "How long do old signing secrets stay valid after we click rotate?",
        },
        {
          id: "m12",
          sender: "agent",
          name: operatorName,
          time: "2d ago",
          body: "The previous secret stays valid during your overlap window so dual-verification passes while you roll workers. Let me know once you've rotated.",
        },
      ],
    },
  ];
}
