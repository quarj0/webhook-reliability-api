const kinds = ["email", "webhook", "slack", "discord", "teams", "pagerduty"] as const;
type Channel = typeof kinds[number];

export type AlertEntitlements = {
  tier: "free" | "paid";
  max_alerts_per_hour: 1 | 5;
  recovery: boolean;
  recovery_available: boolean;
  channels: Channel[];
  settings_enabled: boolean;
};
export type RuleState = "on" | "off" | "unsupported" | "unconfirmed";

const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

export function parseAlertEntitlements(value: unknown): AlertEntitlements | null {
  if (!object(value)) return null;
  const { tier, max_alerts_per_hour, recovery, recovery_available, settings_enabled, channels } = value;
  if ((tier !== "free" && tier !== "paid") || (max_alerts_per_hour !== 1 && max_alerts_per_hour !== 5) ||
      typeof recovery !== "boolean" || typeof recovery_available !== "boolean" ||
      typeof settings_enabled !== "boolean" || !Array.isArray(channels) ||
      !channels.includes("email") || new Set(channels).size !== channels.length ||
      !channels.every(channel => kinds.includes(channel)) || (recovery_available && !recovery)) return null;
  if (tier === "free" && (max_alerts_per_hour !== 1 || recovery || recovery_available || channels.length !== 1)) return null;
  if (tier === "paid" && max_alerts_per_hour !== 5) return null;
  return { tier, max_alerts_per_hour, recovery, recovery_available, settings_enabled, channels };
}

export function alertSettingsAccess(
  policy: AlertEntitlements | null, failure: RuleState, recovery: RuleState,
): "enabled" | "off" | "unconfirmed" {
  if (!policy) return "unconfirmed";
  const anyActive = failure === "on" || (policy.recovery_available && recovery === "on");
  if (policy.settings_enabled && anyActive) return "enabled";
  if (!policy.settings_enabled && failure === "off" && (
    !policy.recovery_available || recovery === "off" || recovery === "unsupported"
  )) return "off";
  return "unconfirmed";
}

/** The old Django contract supports only verified-owner failure email controls. */
export function legacyFailureEmailSnapshot(value: unknown): boolean {
  if (!object(value) || Object.hasOwn(value, "alert_entitlements")) return false;
  return typeof value.enabled === "boolean" &&
    value.recipient_policy === "verified_workspace_owner_only" &&
    typeof value.recipient_email === "string" && value.recipient_email.length > 0 &&
    typeof value.max_alerts_per_hour === "number" && Number.isSafeInteger(value.max_alerts_per_hour) && value.max_alerts_per_hour > 0 &&
    [value.pending_last_24h, value.suppressed_last_24h].every(n => typeof n === "number" && Number.isSafeInteger(n) && n >= 0);
}

export function legacyFailureEmailAccess(initial: unknown, current: unknown): boolean {
  return legacyFailureEmailSnapshot(initial) && legacyFailureEmailSnapshot(current);
}
