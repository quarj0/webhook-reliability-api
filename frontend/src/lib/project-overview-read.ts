import { boundedBackendRead, type BackendRead } from "./bounded-backend-read";
import { isTransientDashboardStatus } from "./dashboard-read-retry";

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
