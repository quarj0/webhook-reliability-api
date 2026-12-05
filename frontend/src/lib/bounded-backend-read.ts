import { isTransientDashboardStatus } from "./dashboard-read-retry";

export type BackendRead<T> = {
  status: number;
  ok: boolean;
  data: T | null;
  headers: Headers;
};

// Bound headers and parsing together, even if an adapter ignores cancellation.
// Return only a settled snapshot; a late response never replaces the result.
export async function boundedBackendRead<T>(
  fetchResponse: (signal: AbortSignal) => Promise<Response>,
  parse: (response: Response) => Promise<T>,
  timeoutMs = 3000,
  includeErrorBody = false,
): Promise<BackendRead<T> | null> {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const deadline = new Promise<null>(resolve => {
      timer = setTimeout(() => { resolve(null); controller.abort(); }, timeoutMs);
    });
    const read = Promise.resolve().then(() => fetchResponse(controller.signal))
      .then(async response => ({
        status: response.status,
        ok: response.ok,
        headers: response.headers,
        data: response.ok ? await parse(response) : includeErrorBody ? await Promise.resolve().then(() => parse(response)).catch(() => null) : null,
      }))
      .catch(() => null);
    return await Promise.race([deadline, read]);
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}

// The project overview performs at most one retry within its existing budget.
// Optional panels and all mutation requests keep their original behavior.
export async function readProjectOverview<T>(
  fetchResponse: (signal: AbortSignal) => Promise<Response>,
  parse: (response: Response) => Promise<T>,
  budgetMs = 5000,
): Promise<BackendRead<T | null> | null> {
  const deadline = Date.now() + budgetMs;
  // A closed or invalid response body must not be mistaken for a network error.
  const read = (timeoutMs: number) =>
    boundedBackendRead(fetchResponse, async response => {
      try {
        return await parse(response);
      } catch {
        return null;
      }
    }, timeoutMs);
  const first = await read(budgetMs);
  if (first && !isTransientDashboardStatus(first.status)) return first;
  const pause = 250 + Math.floor(Math.random() * 250);
  if (deadline - Date.now() < pause + 500) return first;
  await new Promise(resolve => setTimeout(resolve, pause));
  const remaining = deadline - Date.now();
  return remaining >= 500 ? read(remaining) : first;
}
