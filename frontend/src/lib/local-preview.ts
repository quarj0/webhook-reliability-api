export type IncomingSource = { id:string; name:string; provider:string; is_active:boolean; runtime?:string };

const devOrigin = "https://api-dev.hookstride.com";
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function eligiblePreviewSource(source: IncomingSource): boolean {
  return source.is_active === true && uuid.test(source.id) &&
    (source.runtime === "go" || (source.runtime === undefined && source.provider !== "shopify"));
}

export function previewCommand(projectId: string, sourceId: string): string | null {
  if (!uuid.test(projectId) || !uuid.test(sourceId)) return null;
  return "hookstride --env dev --project " + projectId +
    " listen 8000 --path /webhooks --source " + sourceId;
}

export async function checkLocalPreview(
  origin: string,
  fetchSessions: (signal: AbortSignal) => Promise<Response>,
  timeoutMs = 1500,
): Promise<boolean> {
  if (origin !== devOrigin) return false;
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const deadline = new Promise<boolean>(resolve => {
      timer = setTimeout(() => { resolve(false); controller.abort(); }, timeoutMs);
    });
    const check = Promise.resolve().then(() => fetchSessions(controller.signal)).then(async response => {
      if (response.status !== 200) return false;
      const value: unknown = await response.json();
      if (!value || typeof value !== "object" || Array.isArray(value)) return false;
      const sessions = (value as Record<string, unknown>).sessions;
      return Array.isArray(sessions) && sessions.length <= 3 && sessions.every(session =>
        session && typeof session === "object" && uuid.test(session.id) &&
        uuid.test(session.source_id) && typeof session.expires_at === "string" &&
        Number.isFinite(Date.parse(session.expires_at)),
      );
    }).catch(() => false);
    return await Promise.race([deadline, check]);
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}
