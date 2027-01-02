export type IncomingSource = { id:string; name:string; provider:string; is_active:boolean; runtime?:string };

const devOrigin = "https://api-dev.hookstride.com";
export type PreviewEnvironment = "production" | "dev";
export function previewEnvironment(origin?: string, backend?: string): PreviewEnvironment | null {
  if (!origin || origin !== backend) return null;
  if (origin === devOrigin) return "dev";
  return origin === "https://api.hookstride.com" ? "production" : null;
}
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function eligiblePreviewSource(source: IncomingSource): boolean {
  return source.is_active === true && uuid.test(source.id) &&
    (source.runtime === "go" || (source.runtime === undefined && source.provider !== "shopify"));
}

export function previewCommand(projectId: string, sourceId: string, environment: PreviewEnvironment = "dev"): string | null {
  if (!uuid.test(projectId) || !uuid.test(sourceId)) return null;
  if (environment !== "production" && environment !== "dev") return null;
  return "hookstride --env " + environment + " --project " + projectId +
    " listen 8000 --path /webhooks --source " + sourceId;
}

type PreviewReason = "restricted" | "session" | "unavailable" | "invalid";
export type PreviewResult = { available: true } | { available: false; reason: PreviewReason };
const unavailable = (): PreviewResult => ({ available: false, reason: "unavailable" });

export function retryDelay(value: string | null, now = Date.now()): number | null {
  if (value === null) return null;
  if (/^\d+$/.test(value)) {
    const delay = Number(value) * 1000;
    return Number.isSafeInteger(delay) ? delay : null;
  }
  // Do not let Date.parse reinterpret ambiguous numeric-like, normalized
  // invalid dates or non-HTTP strings as an already elapsed retry deadline.
  if (!/^(Mon|Tue|Wed|Thu|Fri|Sat|Sun), \d{2} (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{4} \d{2}:\d{2}:\d{2} GMT$/.test(value)) return null;
  const date = Date.parse(value);
  return Number.isFinite(date) && new Date(date).toUTCString() === value ? Math.max(0, date - now) : null;
}

export async function checkLocalPreview(
  origin: string,
  fetchSessions: (signal: AbortSignal) => Promise<Response>,
  timeoutMs = 5000,
): Promise<{ result: PreviewResult; status: number; retryAfter?: string }> {
  if (!previewEnvironment(origin, origin)) return { result: { available: false, reason: "restricted" }, status: 403 };
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const transient = { result: unavailable(), status: 503 };
  try {
    const deadline = new Promise<typeof transient>(resolve => {
      timer = setTimeout(() => { resolve(transient); controller.abort(); }, timeoutMs);
    });
    const check = Promise.resolve().then(() => fetchSessions(controller.signal)).then(async response => {
      if (response.status === 401) return { result: { available: false, reason: "session" } as PreviewResult, status: 401 };
      if (response.status === 403 || response.status === 404)
        return { result: { available: false, reason: "restricted" } as PreviewResult, status: response.status };
      if (response.status === 429) {
        const value = response.headers.get("Retry-After");
        return { result: unavailable(), status: 429, ...(value !== null && retryDelay(value) !== null ? { retryAfter: value } : {}) };
      }
      if (response.status >= 500) return transient;
      if (response.status !== 200) return { result: { available: false, reason: "invalid" } as PreviewResult, status: 502 };
      const value: unknown = await response.json().catch(() => null);
      const sessions = value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>).sessions : null;
      const valid = Array.isArray(sessions) && sessions.length <= 3 && sessions.every(session =>
        session && typeof session === "object" && typeof session.id === "string" && uuid.test(session.id) &&
        typeof session.source_id === "string" && uuid.test(session.source_id) && typeof session.expires_at === "string" &&
        Number.isFinite(Date.parse(session.expires_at)));
      return { result: valid ? { available: true } as PreviewResult : { available: false, reason: "invalid" } as PreviewResult, status: valid ? 200 : 502 };
    }).catch(() => transient);
    return await Promise.race([deadline, check]);
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}

// At most one fresh BFF retry, including its inventory lookup. A 429 must
// never cause another request sooner than the server asks, even on a slow link.
export async function verifyLocalPreview(
  fetchCheck: (signal: AbortSignal) => Promise<Response>,
  signal: AbortSignal,
  budgetMs = 22000,
): Promise<PreviewResult> {
  const deadline = Date.now() + budgetMs;
  const overall = AbortSignal.any([signal, AbortSignal.timeout(budgetMs)]);
  for (let attempt = 0; attempt < 2 && !overall.aborted; attempt++) {
    let delay = 250 + Math.floor(Math.random() * 250);
    try {
      const response = await fetchCheck(overall);
      if (overall.aborted) return unavailable();
      if (response.status === 401) return { available: false, reason: "session" };
      if (response.status === 403 || response.status === 404) return { available: false, reason: "restricted" };
      if (response.status === 200) {
        const data = await response.json().catch(() => null);
        if (overall.aborted || !data || typeof data !== "object" || Array.isArray(data)) return unavailable();
        return data.available === true ? { available: true } :
          data.reason === "restricted" ? { available: false, reason: "restricted" } : unavailable();
      }
      if (response.status === 429) {
        const requested = retryDelay(response.headers.get("Retry-After"));
        if (requested === null) return unavailable();
        delay = Math.max(delay, requested);
      } else if (response.status !== 503 && response.status !== 504) return unavailable();
    } catch {
      if (overall.aborted) return unavailable();
    }
    if (attempt || deadline - Date.now() <= delay) break;
    await new Promise<void>(resolve => {
      if (overall.aborted) return resolve();
      const finish = () => { clearTimeout(timer); overall.removeEventListener("abort", finish); resolve(); };
      const timer = setTimeout(finish, delay);
      overall.addEventListener("abort", finish, { once: true });
    });
  }
  return unavailable();
}
