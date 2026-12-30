// Operator API routes: /internal/operator/{workspaces,billing,support,incidents,maintenance,audit,delivery}/

// Operator API routes: /internal/operator/{workspaces,billing,support,incidents,maintenance,audit,delivery}/
// ============================================================================

export type OpsView =
  | "overview"
  | "delivery"
  | "workspaces"
  | "billing"
  | "support"
  | "incidents"
  | "audit"
  | "system";

export type PeriodDays = 1 | 7 | 30;
export type TicketPriority = "urgent" | "high" | "normal";
export type TicketStatus =
  | "awaiting_human"
  | "open"
  | "waiting_on_user"
  | "resolved";
export type MessageSender = "user" | "bot" | "agent" | "system" | "note";
export type RefundStatus = "flagged" | "approved" | "reviewed" | "dismissed";
export type IncidentSeverity = "minor" | "major" | "critical";
export type IncidentStatus =
  | "investigating"
  | "identified"
  | "monitoring"
  | "resolved";
export type IncidentSource = "ops_console" | "betterstack";
export type MaintenanceStatus = "scheduled" | "in_progress" | "completed";
export type AuditCategory =
  | "support"
  | "workspace"
  | "billing"
  | "delivery"
  | "incident"
  | "maintenance";

export interface DailyDeliveryStat {
  date: string;
  accepted: number;
  delivered: number;
  failed: number;
  recovered: number;
}

export interface OpsOverviewSnapshot {
  days: PeriodDays;
  start: string;
  as_of: string;
  retention_days: number;
  test_workspaces_excluded: number;
  delivery: {
    accepted: number;
    delivered: number;
    failed: number;
    recovered: number;
    waiting: number;
    success_rate: number | null;
    queue: {
      due: number;
      scheduled: number;
      delivering: number;
      expired: number;
      oldest_due_seconds: number | null;
    };
    daily: DailyDeliveryStat[];
  };
  growth: {
    signups: number;
    new_workspaces: number;
    active_workspaces: number;
    activated_workspaces: number;
  };
  billing: {
    charges_minor: number;
    refunds_minor: number;
    refunds_for_review: number;
    team_expiring: number;
    flex_remaining: number;
  };
  support: {
    open: number;
    urgent: number;
  };
  operations: {
    service: {
      state: "operational" | "degraded" | "unavailable";
      checks: {
        database?: boolean | null;
        cache?: boolean | null;
        delivery_pipeline?: boolean | null;
      };
    };
    /** Matches ops/operator/worker.test.mjs contract exactly. */
    backup: {
      state: "verified" | "overdue" | "unknown" | "unavailable";
      verified_at: string | null;
    };
  };
}

export interface PollingStreamRow {
  ws: string;
  group: string;
  backlog: number;
  oldestSec: number | null;
  floor: string;
  health: "Healthy" | "Lagging" | "Gap risk";
}

export interface FailedDeliveryRow {
  eventId: string;
  ws: string;
  slug: string;
  destination: string;
  transport: "http" | "polling";
  eventType: string;
  statusCode: number | null;
  attempts: number;
  lastError: string;
  failedAt: string;
  state: "failed" | "replayed" | "paused";
}

export interface WorkspaceDestination {
  id: string;
  label: string;
  transport: "http" | "polling";
  status: "active" | "paused";
}

export interface WorkspaceRow {
  name: string;
  slug: string;
  owner: string;
  plan: "free" | "flex" | "team";
  accepted: number;
  quota: number;
  flexCredits: number;
  dest: string;
  status: "active" | "near_limit" | "suspended";
  projects: string[];
  destinations: WorkspaceDestination[];
}

export interface RefundReviewRow {
  ws: string;
  ref: string;
  amount: number;
  reason: string;
  status: RefundStatus;
  note?: string;
  updatedAt?: string;
}

export interface ExpiringPassRow {
  ws: string;
  expires: string;
  ev24h: number;
  risk: "High" | "Medium" | "Low";
}

export interface SupportMessage {
  id: string;
  sender: MessageSender;
  name?: string;
  time: string;
  body: string;
}

export interface SupportContextChip {
  label: string;
  detail: string;
  tone: "emerald" | "amber" | "rose" | "indigo";
}

export interface SupportThread {
  id: string;
  ws: string;
  slug: string;
  plan: "free" | "flex" | "team";
  quotaPct: number;
  flexRemaining: number;
  userName: string;
  userEmail: string;
  userOnline: boolean;
  subject: string;
  priority: TicketPriority;
  status: TicketStatus;
  assignedTo: string | null;
  unread: boolean;
  age: string;
  recentContext: SupportContextChip[];
  messages: SupportMessage[];
}

export interface IncidentUpdate {
  id: string;
  status: IncidentStatus;
  message: string;
  time: string;
  actor: string;
}

export interface IncidentRow {
  id: string;
  title: string;
  severity: IncidentSeverity;
  status: IncidentStatus;
  source: IncidentSource;
  component: string;
  publishedToStatusPage: boolean;
  startedAt: string;
  updates: IncidentUpdate[];
}

export interface MaintenanceRow {
  id: string;
  title: string;
  component: string;
  windowStart: string;
  windowEnd: string;
  message: string;
  status: MaintenanceStatus;
}

export interface AuditLogEntry {
  id: string;
  timestamp: string;
  actor: string;
  category: AuditCategory;
  action: string;
  target: string;
  reason: string;
}

export interface OpsDashboardProps {
  operatorName?: string;
  initialView?: OpsView;
  environmentLabel?: string;
  /** Set true once wired to real Worker /api/* proxy endpoints. */
  liveMode?: boolean;
}


export interface LegacyDeliverySnapshot {
  days: PeriodDays;
  start: string;
  as_of: string;
  window_basis: "accepted_at";
  coverage: "legacy_django_production_excluding_go_handoffs";
  go: { available: false; report: null };
  queue: OpsOverviewSnapshot["delivery"]["queue"] | null;
  queue_lower_bound: 100001 | null;
  failed_count: number | null;
  failed_count_lower_bound: 100001 | null;
  failed_deliveries: Array<{
    eventId: string;
    workspaceId: string;
    projectId: string;
    destinationId: string;
    attempts: number;
    httpStatus: number | null;
    lastAttemptAt: string | null;
    failure: string;
  }>;
  next_page: number | null;
}
