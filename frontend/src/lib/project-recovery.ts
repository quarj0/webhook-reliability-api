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
