// Only used for idempotent dashboard reads. Never wrap a mutation in this helper.
const retryStatuses = new Set([502, 503, 504]);
const delays = [250, 750] as const;

export function isTransientDashboardStatus(status: number): boolean {
  return retryStatuses.has(status);
}

export async function retryDashboardRead(
  request: (signal: AbortSignal) => Promise<Response>,
  sleep: (ms: number) => Promise<void> = (ms) =>
    new Promise((resolve) => setTimeout(resolve, ms)),
): Promise<Response> {
  for (let attempt = 0; ; attempt += 1) {
    let response: Response;
    try {
      response = await request(AbortSignal.timeout(3000));
    } catch (error) {
      if (attempt >= delays.length) throw error;
      await sleep(delays[attempt]);
      continue;
    }
    if (!isTransientDashboardStatus(response.status) || attempt >= delays.length) {
      return response;
    }
    // Release the upstream response before attempting another safe read.
    void response.body?.cancel().catch(() => undefined);
    await sleep(delays[attempt]);
  }
}
