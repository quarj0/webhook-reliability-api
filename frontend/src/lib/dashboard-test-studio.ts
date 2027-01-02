export const TEST_STUDIO_WORKFLOW = "test_studio_v1";
export const QUICK_TEST_WORKFLOW = "destination_quick_test_v1";
export type SessionTestWorkflow = typeof TEST_STUDIO_WORKFLOW | typeof QUICK_TEST_WORKFLOW;
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

export function validStudioDraft(eventType: unknown, payload: unknown): boolean {
  if (typeof eventType !== "string" || !eventType.trim() || !/^[ -~]{1,160}$/.test(eventType)
      || typeof payload !== "string" || !payload || payload.length > 256 * 1024
      || new TextEncoder().encode(payload).byteLength > 256 * 1024) return false;
  try { JSON.parse(payload); return true; } catch { return false; }
}

export function matchesSessionTestCapability(
  value: unknown, project: string, destination: string, workflow: SessionTestWorkflow,
): boolean {
  if (!value || typeof value !== "object") return false;
  const capability = value as Record<string, unknown>;
  return capability.authorization === "dashboard_session" && capability.dispatch === "live"
    && capability.workflow === workflow && capability.project === project
    && capability.destination === destination;
}

export function matchedSessionTestReceipt(
  value: unknown, project: string, destination: string, requestId: string, workflow: SessionTestWorkflow,
): string | null {
  if (!value || typeof value !== "object") return null;
  const receipt = value as Record<string, unknown>;
  return receipt.authorization === "dashboard_session" && receipt.workflow === workflow
    && receipt.project === project && receipt.destination === destination && receipt.request_id === requestId
    && typeof receipt.id === "string" && uuid.test(receipt.id) ? receipt.id : null;
}

export function matchedStudioReceipt(value: unknown, project: string, destination: string, requestId: string) {
  return matchedSessionTestReceipt(value, project, destination, requestId, TEST_STUDIO_WORKFLOW);
}

export function testReadinessMessage(status: number, value?: unknown) {
  if (status === 503 && value && typeof value === "object" &&
      (value as Record<string, unknown>).code === "PROJECT_DELIVERY_PENDING")
    return "Production delivery setup is pending for this project. No test was sent.";
  if (status === 401) return "Sign in again to check test access.";
  if (status === 403) return "Your current role or session cannot send tests.";
  if (status === 404) return "This project or destination is unavailable for live tests.";
  if (status === 429) return "Too many test checks. Try again shortly.";
  if (status >= 500) return "The delivery service could not confirm test access. No test was sent.";
  return "Dashboard session tests are unavailable for this destination.";
}
