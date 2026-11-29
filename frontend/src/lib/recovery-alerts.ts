export type RecoveryAlertState = {
  enabled: boolean;
  recipient_email: string;
  history_gap: boolean;
};

export type RecoveryAlertResult =
  | { kind: "ready"; state: RecoveryAlertState }
  | { kind: "unsupported" }
  | { kind: "unavailable" };

export function parseRecoveryAlerts(value: unknown): RecoveryAlertState | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  if (
    typeof v.enabled !== "boolean" ||
    typeof v.history_gap !== "boolean" ||
    typeof v.recipient_email !== "string" ||
    v.recipient_email.length > 254 ||
    !/^[^\s@]+@[^\s@]+$/.test(v.recipient_email)
  ) return null;
  return { enabled: v.enabled, recipient_email: v.recipient_email, history_gap: v.history_gap };
}

export async function readRecoveryAlerts(response: Response | null): Promise<RecoveryAlertResult> {
  if (response?.status === 404) return { kind: "unsupported" };
  if (!response?.ok) return { kind: "unavailable" };
  try {
    const state = parseRecoveryAlerts(await response.json());
    return state ? { kind: "ready", state } : { kind: "unavailable" };
  } catch {
    return { kind: "unavailable" };
  }
}
