export type RecoveryDestination = { id: string; name: string; active: boolean; enabled: boolean; effective: boolean };
export type RecoverySettings = {
  included: boolean; available: boolean; default_enabled: boolean;
  window_hours: number; max_replays_per_event: number;
  destinations: RecoveryDestination[];
};

export function parseRecoverySettings(value: unknown): RecoverySettings | null {
  if (!value || typeof value !== "object") return null;
  const row = value as Partial<RecoverySettings>;
  if (typeof row.included !== "boolean" || typeof row.available !== "boolean" ||
      typeof row.default_enabled !== "boolean" || !Number.isSafeInteger(row.window_hours) ||
      (row.window_hours ?? 0) < 1 || !Number.isSafeInteger(row.max_replays_per_event) ||
      (row.max_replays_per_event ?? 0) < 1 || !Array.isArray(row.destinations)) return null;
  if (!row.destinations.every(item => item && typeof item.id === "string" &&
    typeof item.name === "string" && typeof item.active === "boolean" &&
    typeof item.enabled === "boolean" && typeof item.effective === "boolean")) return null;
  if (new Set(row.destinations.map(item => item.id)).size !== row.destinations.length) return null;
  return row as RecoverySettings;
}

export function recoveryPolicyStatus(state: RecoverySettings | null | undefined, destinationId: string, active = true) {
  if (!state) return "Auto-Replay Unavailable";
  if (!state.included) return "Manual Only";
  const row = state.destinations.find(item => item.id === destinationId);
  if (!row) return "Auto-Replay Unavailable";
  return !row.enabled ? "Manual Only"
    : !active || !row.active ? "Auto-Replay Paused"
    : row.effective && state.available ? "Auto-Replay ON"
    : "Auto-Replay Unavailable";
}


// Current dashboard recovery contract. Validate and copy only known metadata;
// never advertise preview-only sweep modes or editable caps from an unknown
// backend shape. The original parser remains available for the legacy UI.
export type DashboardRecoverySettings = RecoverySettings & {
  trigger: "successful_delivery";
  eligible_failure: "receiver_http_5xx";
};
const recoveryUUID = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
export function parseDashboardRecoverySettings(value: unknown): DashboardRecoverySettings | null {
  const settings = parseRecoverySettings(value);
  if (!settings || !value || typeof value !== "object" ||
    !("trigger" in value) || value.trigger !== "successful_delivery" ||
    !("eligible_failure" in value) || value.eligible_failure !== "receiver_http_5xx" ||
    (settings.available && !settings.included) ||
    (settings.default_enabled && !settings.included) ||
    settings.destinations.some(item => !recoveryUUID.test(item.id) ||
      (item.effective && (!settings.available || !item.active || !item.enabled)))) return null;
  return {
    included: settings.included, available: settings.available,
    default_enabled: settings.default_enabled, window_hours: settings.window_hours,
    max_replays_per_event: settings.max_replays_per_event,
    trigger: value.trigger, eligible_failure: value.eligible_failure,
    destinations: settings.destinations.map(({id, name, active, enabled, effective}) =>
      ({id, name, active, enabled, effective})),
  };
}

export function dashboardRecoveryDisplay(
  state: DashboardRecoverySettings | null, destinationId: string,
  active: boolean, inventoryAvailable: boolean, inventoryEnabled: boolean,
) {
  const row = state?.destinations.find(item => item.id === destinationId);
  // Independent reads can race with a destination pause or opt-out. Require
  // both the inventory and recovery contract to confirm an effective policy.
  const effective = !!(state?.included && state.available && row?.effective &&
    row.active && row.enabled && active && inventoryAvailable && inventoryEnabled);
  const enabled = row && state && !inventoryAvailable ? state.included && row.enabled : inventoryEnabled;
  let status = recoveryPolicyStatus(state, destinationId, active);
  if (status === "Auto-Replay ON" && !effective) status = "Auto-Replay Unavailable";
  return {
    enabled, effective, status, policyKnown: !!row,
    mode: row && state?.included ? "on-recovery" : "",
    maxAttempts: row && state?.included ? state.max_replays_per_event : "",
    windowHours: row && state?.included ? state.window_hours : null,
  };
}
