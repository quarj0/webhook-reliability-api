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

export type Project = {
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
  expires_at: string | null;
  last_used_at: string | null;
  created_at: string;
};

export type Usage = {
  current: { accepted_events?: number; event_count?: number; [key: string]: unknown };
  history: unknown[];
  subscription: Subscription | null;
};
