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

/** Bound both the optional fetch and body consumption, even if an adapter
 * ignores the abort signal. No retry or fallback to a fabricated preference. */
export async function loadRecoveryAlerts(
  fetchState: (signal: AbortSignal) => Promise<Response>,
  timeoutMs = 2500,
): Promise<RecoveryAlertResult> {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const deadline = new Promise<RecoveryAlertResult>(resolve => {
      timer = setTimeout(() => {
        resolve({ kind: "unavailable" });
        controller.abort();
      }, timeoutMs);
    });
    const read = Promise.resolve().then(() => fetchState(controller.signal))
      .then(readRecoveryAlerts)
      .catch((): RecoveryAlertResult => ({ kind: "unavailable" }));
    return await Promise.race([deadline, read]);
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}
