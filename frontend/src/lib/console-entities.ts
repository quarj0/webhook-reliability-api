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
  list_amount_minor?: number;
  list_currency?: string;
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
  renewal_price_changed?: boolean;
  active: boolean;
  paid_until: string | null;
  renewal_configured: boolean;
  renewal_enabled?: boolean;
  renewal_consent_pending?: boolean;
  payment_pending: boolean;
  next_plan: "free" | "flex";
};
export type BillingResponse = {
  usd_list_catalog?: unknown;
  plan_limits?: Partial<Record<"free" | "flex" | "team", {retention_days:number; polling_groups:number}>>;
  commercial_plan?: "free" | "flex" | "team" | "custom";
  free_monthly_event_quota?: number | null;
  staging_catalog_preview?: unknown;
  workspace_team_change?: WorkspaceTeamChange;
  workspace_downgrade?: unknown;
  resource_limits?: unknown;
  resource_limits_unlimited?: unknown;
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

