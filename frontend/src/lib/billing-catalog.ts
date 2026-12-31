export const RETENTION_OPTIONS = [
  ...Array.from({ length: 84 }, (_, i) => i + 7),
  ...Array.from({ length: 9 }, (_, i) => 120 + i * 30),
];

export type PlanId = "free" | "flex" | "team" | "custom";

export interface FlexPack {
  id: "flex_25k" | "flex_100k" | "flex_250k" | "flex_1m";
  credits: number;
  priceUsd: number;
}

export const FLEX_PACKS: readonly FlexPack[] = [
  { id: "flex_25k", credits: 25_000, priceUsd: 5.0 },
  { id: "flex_100k", credits: 100_000, priceUsd: 12.5 },
  { id: "flex_250k", credits: 250_000, priceUsd: 24.5 },
  { id: "flex_1m", credits: 1_000_000, priceUsd: 62.0 },
];

export const PAYLOAD_CREDIT_BANDS = [
  { range: "0–64 KiB", credits: 1 },
  { range: "Over 64–128 KiB", credits: 2 },
  { range: "Over 128–192 KiB", credits: 3 },
  { range: "Over 192–256 KiB", credits: 4 },
] as const;

export const CAPABILITY_FLAGS = {
  catalogVersion: "continuity-draft-3",
  checkoutUsesAuthorizedCatalogOnly: true,
  whiteLabelCustomLogoAndDomainLive: false,
  sdksPublished: false,
} as const;

/** Advisory client preview only; PR #1176 is authoritative. */
export function estimateTeamMonthlyUsd(monthlyCredits: number): {
  totalUsd: number;
  requiresSales: boolean;
} {
  const included = 250_000;
  if (monthlyCredits <= included) return { totalUsd: 35, requiresSales: false };
  if (monthlyCredits > 10_000_000) return { totalUsd: 0, requiresSales: true };

  const band1 = Math.max(0, Math.min(monthlyCredits, 5_000_000) - included);
  const band2 = Math.max(0, monthlyCredits - 5_000_000);

  const totalUsd = 35 + (band1 / 100_000) * 3 + (band2 / 100_000) * 2;

  return { totalUsd, requiresSales: false };
}

export interface CustomQuoteInput {
  monthlyCredits: number; // >= 1_000_000
  projects: number; // 10..50
  retentionDays: number; // 7..90 or 30-day steps up to 360
  deliveriesPerSec: number; // 50..200
}

/** Advisory client preview only; PR #1176 is authoritative. */
export function estimateCustomMonthlyUsd(input: CustomQuoteInput): {
  baseUsd: number;
  creditsUsd: number;
  projectsUsd: number;
  retentionUsd: number;
  throughputUsd: number;
  totalUsd: number;
  requiresSales: boolean;
} {
  if (input.monthlyCredits > 10_000_000 || input.deliveriesPerSec > 200) {
    return {
      baseUsd: 100,
      creditsUsd: 0,
      projectsUsd: 0,
      retentionUsd: 0,
      throughputUsd: 0,
      totalUsd: 0,
      requiresSales: true,
    };
  }

  const baseUsd = 100;
  const credits = Math.max(1_000_000, input.monthlyCredits);
  const band1 = Math.max(0, Math.min(credits, 5_000_000) - 1_000_000);
  const band2 = Math.max(0, credits - 5_000_000);
  const creditsUsd = (band1 / 100_000) * 2 + (band2 / 100_000) * 1.5;

  const extraProjects = Math.max(0, Math.min(50, input.projects) - 10);
  const projectsUsd = extraProjects * 2;

  const extraRetentionBlocks =
    input.retentionDays > 90
      ? Math.ceil((Math.min(360, input.retentionDays) - 90) / 30)
      : 0;
  const retentionUsd = extraRetentionBlocks * (credits / 100_000) * 0.75;

  const extraThroughputBlocks = Math.max(
    0,
    Math.ceil((input.deliveriesPerSec - 50) / 25),
  );
  const throughputUsd = extraThroughputBlocks * 20;

  return {
    baseUsd,
    creditsUsd,
    projectsUsd,
    retentionUsd,
    throughputUsd,
    totalUsd: baseUsd + creditsUsd + projectsUsd + retentionUsd + throughputUsd,
    requiresSales: false,
  };
}

// backend-dev apps/billing/plan_policy.py WORKSPACE_EVENT_RATES applies only
// to the Go fleet admission path, not the Django project request throttle.
export const intakeScope =
  "These intake limits apply to workspaces with workspace-level API intake rate enforcement. Projects share the limit, and each destination counts separately. Individual projects and other API routes may have lower request limits.";
export const WORKSPACE_EVENT_RATES = {
  free: 10,
  flex: 50,
  team: 100,
  custom: 200,
} as const;

export function apiIntakeLabel(plan: keyof typeof WORKSPACE_EVENT_RATES) {
  return `up to ${WORKSPACE_EVENT_RATES[plan]} events/s`;
}
