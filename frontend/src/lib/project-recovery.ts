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
type RecoveryTrigger = "successful_delivery" | "scheduled_sweeps";
type DashboardRecoveryDestination = RecoveryDestination & {
  trigger?: RecoveryTrigger; max_replays_per_event?: number;
};
export type DashboardRecoverySettings = Omit<RecoverySettings, "destinations"> & {
  trigger: "successful_delivery";
  eligible_failure: "receiver_http_5xx";
  configurable: boolean;
  plan_max_replays_per_event: number;
  available_triggers: RecoveryTrigger[];
  destinations: DashboardRecoveryDestination[];
};
const recoveryUUID = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const validTrigger = (value: unknown): value is RecoveryTrigger =>
  value === "successful_delivery" || value === "scheduled_sweeps";
const validCap = (value: unknown): value is number =>
  typeof value === "number" && Number.isInteger(value) && value >= 1 && value <= 10;
export function parseDashboardRecoverySettings(value: unknown): DashboardRecoverySettings | null {
  const settings = parseRecoverySettings(value);
  if (!settings || !value || typeof value !== "object" ||
    !("trigger" in value) || value.trigger !== "successful_delivery" ||
    !("eligible_failure" in value) || value.eligible_failure !== "receiver_http_5xx" ||
    settings.max_replays_per_event !== 1 || (settings.available && !settings.included) ||
    (settings.default_enabled && !settings.included) ||
    settings.destinations.some(item => !recoveryUUID.test(item.id) ||
      (item.effective && (!settings.available || !item.active || !item.enabled)))) return null;
  const metadata = value as Record<string, unknown>;
  const extended = ["configurable","plan_max_replays_per_event","available_triggers"].some(k => k in metadata);
  // Legacy paid responses expose the one-shot cap, not the expanded plan.
  // Normalize that exact cap so parse/serialize/parse remains idempotent.
  let configurable = false, planCap = settings.included ? 1 : 0;
  let triggers: RecoveryTrigger[] = [];
  if (extended) {
    const advertised = metadata.available_triggers;
    if (typeof metadata.configurable !== "boolean" ||
        typeof metadata.plan_max_replays_per_event !== "number" ||
        ![0,1,3,10].includes(metadata.plan_max_replays_per_event) ||
        !Array.isArray(advertised) || !advertised.every(validTrigger) ||
        new Set(advertised).size !== advertised.length) return null;
    configurable = metadata.configurable;
    planCap = metadata.plan_max_replays_per_event;
    triggers = advertised;
    if ((settings.included !== (planCap > 0)) ||
        (!configurable && triggers.length !== 0) ||
        (configurable && (!settings.included || !settings.available || planCap === 1 ||
          !triggers.includes("successful_delivery") || triggers.includes("scheduled_sweeps") !== (planCap === 10)))) return null;
  }
  const destinations: DashboardRecoveryDestination[] = [];
  for (const item of settings.destinations) {
    const {id,name,active,enabled,effective} = item;
    const supplied = item as DashboardRecoveryDestination;
    if (extended) {
      if (!validTrigger(supplied.trigger) || !validCap(supplied.max_replays_per_event)) return null;
      if (effective && (configurable ?
        (!triggers.includes(supplied.trigger) || supplied.max_replays_per_event > planCap) :
        (supplied.trigger !== "successful_delivery" || supplied.max_replays_per_event !== 1))) return null;
      destinations.push({id,name,active,enabled,effective,trigger:supplied.trigger,max_replays_per_event:supplied.max_replays_per_event});
    } else destinations.push({
      id,name,active,enabled,effective,trigger:"successful_delivery",max_replays_per_event:settings.max_replays_per_event,
    });
  }
  return {
    included: settings.included, available: settings.available,
    default_enabled: settings.default_enabled, window_hours: settings.window_hours,
    max_replays_per_event: settings.max_replays_per_event,
    trigger: value.trigger, eligible_failure: value.eligible_failure,
    configurable, plan_max_replays_per_event: planCap, available_triggers: triggers,
    destinations,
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
  const configurable = !!(row && state?.configurable && state.available && row.active && row.enabled &&
    active && inventoryAvailable && inventoryEnabled);
  return {
    enabled, effective, status, policyKnown: !!row, configurable,
    included: row && state ? state.included : undefined,
    mode: row && state?.included ? (row.trigger === "scheduled_sweeps" ? "scheduled" : "on-recovery") : "",
    maxAttempts: row && state?.included ? row.max_replays_per_event ?? state.max_replays_per_event : "",
    windowHours: row && state?.included ? state.window_hours : null,
    availableModes: configurable ? state!.available_triggers.map(trigger =>
      trigger === "scheduled_sweeps" ? "scheduled" : "on-recovery") : [],
    planMaxAttempts: configurable ? state!.plan_max_replays_per_event : 0,
  };
}
