export type TeamMember = {
  id: string;
  user_id: string;
  email: string;
  role: string;
};
export type TeamInvitation = {
  id: string;
  email: string;
  role: string;
  expires_at: string;
};
export type TeamResponse = {
  account: { id: string; name: string };
  role: string;
  can_invite?: boolean;
  members: TeamMember[];
  invitations: TeamInvitation[];
};

export type Plan = {
  amount_major: number;
  currency: string;
  description: string;
  billing_kind: string;
  monthly_event_quota: number | null;
  credits_per_purchase: number;
};
export type BillingRecord = {
  reference: string;
  plan_code: string;
  amount_minor: number;
  currency: string;
  status: string;
  created_at: string;
};
export type BillingRefund = {
  id: string;
  payment_reference: string;
  refund_reference: string;
  amount_minor: number;
  currency: string;
  status: string;
  requires_review: boolean;
  entitlement_adjusted: boolean;
  updated_at: string;
};
export type WorkspaceTeamChange = {
  active: boolean;
  paid_until: string | null;
  renewal_configured: boolean;
  payment_pending: boolean;
  next_plan: "free" | "flex";
};
export type BillingResponse = {
  free_monthly_event_quota?: number | null;
  staging_catalog_preview?: unknown;
  workspace_team_change?: WorkspaceTeamChange;
  resource_limits?: unknown;
  workspace_plan_features?: import("@/lib/types").WorkspacePlanFeatures | null;
  plan_feature_catalog?: Record<string, Record<string, boolean>>;
  plan_quote_verification?: boolean;
  flex_max_bundles_per_checkout?: number;
  notification_credits?: unknown;
  workspace_allowance?: import("@/lib/types").Usage["allowance"];
  subscription: {
    plan_code: string;
    provider: string;
    status: string;
    current_period_end: string | null;
    flex_credits: number;
    auto_renew_available?: boolean;
    auto_renew?: boolean;
    renewal_pending?: boolean;
    renewal_consent_pending?: boolean;
  };
  plans: Record<string, Plan>;
  records: BillingRecord[];
  refunds?: BillingRefund[];
};

export type IncomingSource = {
  advanced_conditions?: boolean;
  runtime?: "go";
  ingest_origin?: string;
  id: string;
  name: string;
  provider: string;
  routing: string;
  reference_path: string;
  is_active: boolean;
  created_at: string;
};
export type IncomingRoute = {
  conditions?: unknown;
  id: string;
  source: string;
  endpoint: string;
  event_pattern: string;
  match_path: string;
  match_value: string;
  is_active: boolean;
};
export type IncomingBinding = {
  id: string;
  source: string;
  endpoint: string;
  reference: string;
};
export type IncomingRegistrationKey = {
  id: string;
  source: string;
  endpoint: string;
  name: string;
  masked_key: string;
  expires_at: string;
  is_active: boolean;
};
