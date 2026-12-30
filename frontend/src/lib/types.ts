export type Membership = {
  role: string;
  account: { id: string; name: string };
};

export type CurrentUser = {
  user: { id: number | string; email: string; username?: string };
  memberships: Membership[];
};

export type Subscription = {
  provider: string;
  plan_code: string;
  status: string;
  current_period_end?: string | null;
};

export type WorkspacePlanFeatures = {
  retention_days?: number;
  version: number;
  plan: "free" | "flex" | "team" | "custom";
  included: Record<string, boolean>;
  available?: Record<string, boolean>;
};

export type Project = {
  destination_reachability?: boolean;
  destination_live_url_check?: boolean;
  destination_reachability_required?: boolean;
  atomic_destination_contract?: boolean;
  workspace_plan_features?: WorkspacePlanFeatures | null;
  event_api_origin?: string;
  id: string;
  account_id: string;
  account_name: string;
  name: string;
  slug: string;
  role: string | null;
  is_active: boolean;
  monthly_event_quota: number | null;
  subscription: Subscription | null;
};

export type ApiKey = {
  id: string;
  name: string;
  masked_key: string;
  is_active: boolean;
  revoked_at?: string | null;
  expires_at: string | null;
  last_used_at: string | null;
  created_at: string;
};

export type Usage = {
  allowance?: {
    allowance_type: "credits" | "monthly";
    allowance_window?: "prepaid_period" | "calendar_month" | "credits";
    team_periods?: Array<{ start: string; end: string; limit: number | null; used: number; remaining: number | null }>;
    workspace_monthly_events?: number;
    workspace_events_accepted?: number;
    workspace_go_events_reconciled?: number;
    workspace_go_events_reserved?: number;
    workspace_go_usage_observed_at?: string | null;
    workspace_allowance_observation_version?: 1;
    workspace_allowance_live?: boolean | null;
    workspace_allowance_observation_basis?: string | null;
    workspace_allowance_calendar_used?: number;
    workspace_flex_credits_remaining?: number | null;
    event_quota: number | null;
    events_remaining: number | null;
    flex_credits_remaining: number | null;
    effective_plan: string;
  };
  current: {
    accepted_events?: number;
    event_count?: number;
    events_ingested?: number;
    events_delivered?: number;
    events_failed?: number;
    delivery_attempts?: number;
    event_quota?: number | null;
    events_remaining?: number | null;
    period_start?: string;
    [key: string]: unknown;
  };
  history: unknown[];
  subscription: Subscription | null;
};

export type PageResult<T> = {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
};

export type Destination = {
  id: string;
  name: string;
  url: string;
  auto_replay_enabled?: boolean;
  is_active: boolean;
  created_at: string;
  updated_at: string;
};

export type DeliveryEvent = {
  id: string;
  endpoint: string;
  replayed_from: string | null;
  event_type: string;
  destination_name: string;
  origin: "api" | "incoming" | "replay";
  api_key_name: string;
  api_key_identifier: string;
  client_user_agent: string;
  status: "pending" | "delivering" | "delivered" | "failed" | "held_for_credits" | "expired_for_credits";
  credit_hold_expires_at?: string;
  transport?: "http" | "polling" | null;
  polling?: {
    position:string;
    consumer_groups:number;
    polled_groups:number;
    acknowledged_groups:number;
    state:"queued"|"polled"|"acknowledged"|"no_consumers";
  } | null;
  attempt_count: number;
  last_error: string;
  next_attempt_at: string | null;
  created_at: string;
  delivered_at: string | null;
};

export type DeliveryAttempt = {
  attempt_number: number;
  status_code: number | null;
  duration_ms: number | null;
  internal_pre_dispatch_ms?: number | null;
  due_wait_ms?: number | null;
  receiver_response_ms?: number | null;
  request_method: string;
  request_url: string;
  request_headers: Record<string, string>;
  request_body: string;
  response_headers: Record<string, string>;
  response_body: string;
  error: string;
  created_at: string;
};

export type DeliveryEventDetail = DeliveryEvent & {
  payload: unknown;
  endpoint_url: string;
  inbound: null | {
    message_id: string;
    source_name: string;
    provider: string;
    received_at: string;
    route_count: number;
  };
  attempts: DeliveryAttempt[];
};

export type DeliveryStats = {
  project: string;
  events: {
    total: number;
    delivered: number;
    failed: number;
    pending: number;
    success_rate: number;
  };
};
