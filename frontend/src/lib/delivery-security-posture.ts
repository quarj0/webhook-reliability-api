export type DeliverySecurityPosture = {
  project_id: string;
  environment: "production";
  policy_version: 1;
  public_destination_policy: "required";
  diagnostic_redaction_policy: "required";
  runtime_verification: "not_attested" | "recent_worker_observation";
  observed_at: string | null;
};

export function parseDeliverySecurityPosture(value: unknown, project: string, now = Date.now()): DeliverySecurityPosture | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  if (v.project_id !== project || v.environment !== "production" || v.policy_version !== 1 ||
      v.public_destination_policy !== "required" || v.diagnostic_redaction_policy !== "required") return null;
  let observed: string | null = null;
  if (v.runtime_verification === "recent_worker_observation") {
    if (typeof v.observed_at !== "string" || !/(?:Z|[+-]\d{2}:\d{2})$/.test(v.observed_at)) return null;
    const ms = Date.parse(v.observed_at);
    if (!Number.isFinite(ms) || ms < now - 930_000 || ms > now + 30_000) return null;
    observed = new Date(ms).toISOString();
  } else if (v.runtime_verification !== "not_attested" || v.observed_at !== null) return null;
  // Explicit response field allowlist; never return network or credential data.
  return { project_id: project, environment: "production", policy_version: 1, public_destination_policy: "required",
    diagnostic_redaction_policy: "required", runtime_verification: observed ? "recent_worker_observation" : "not_attested",
    observed_at: observed };
}
