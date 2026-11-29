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
  parseErrorBody = false,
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
        data: response.ok || parseErrorBody ? await parse(response) : null,
      }))
      .catch(() => null);
    return await Promise.race([deadline, read]);
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}
