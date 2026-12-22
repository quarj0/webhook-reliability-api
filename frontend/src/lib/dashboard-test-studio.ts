export const TEST_STUDIO_WORKFLOW = "test_studio_v1";
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

export function validStudioDraft(eventType: unknown, payload: unknown): boolean {
  if (typeof eventType !== "string" || !eventType.trim() || !/^[ -~]{1,160}$/.test(eventType)
      || typeof payload !== "string" || !payload || payload.length > 256 * 1024
      || new TextEncoder().encode(payload).byteLength > 256 * 1024) return false;
  try { JSON.parse(payload); return true; } catch { return false; }
}

export function matchedStudioReceipt(
  value: unknown, project: string, destination: string, requestId: string,
): string | null {
  if (!value || typeof value !== "object") return null;
  const receipt = value as Record<string, unknown>;
  return receipt.workflow === TEST_STUDIO_WORKFLOW
    && receipt.project === project && receipt.destination === destination && receipt.request_id === requestId
    && typeof receipt.id === "string" && uuid.test(receipt.id) ? receipt.id : null;
}
