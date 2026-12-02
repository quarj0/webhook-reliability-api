// Only used for idempotent dashboard reads. Never wrap a mutation in this helper.
const retryStatuses = new Set([502, 503, 504, 520, 521, 522, 523, 524]);
const delays = [250, 750] as const;

export function isTransientDashboardStatus(status: number): boolean {
  return retryStatuses.has(status);
}

export async function retryDashboardRead(
  request: (signal: AbortSignal) => Promise<Response>,
  sleep: (ms: number) => Promise<void> = (ms) =>
    new Promise((resolve) => setTimeout(resolve, ms)),
  random: () => number = Math.random,
): Promise<Response> {
  for (let attempt = 0; ; attempt += 1) {
    let response: Response;
    try {
      response = await request(AbortSignal.timeout(3000));
    } catch (error) {
      if (attempt >= delays.length) throw error;
      await sleep(delays[attempt] + Math.floor(random() * delays[attempt]));
      continue;
    }
    if (!isTransientDashboardStatus(response.status) || attempt >= delays.length) {
      return response;
    }
    // Release the upstream response before attempting another safe read.
    void response.body?.cancel().catch(() => undefined);
    await sleep(delays[attempt] + Math.floor(random() * delays[attempt]));
  }
}
