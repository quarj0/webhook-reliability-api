export function secureOrigin(value) {
  const url = new URL(value);
  if (url.protocol !== "https:" || url.username || url.password || url.search || url.hash || url.pathname !== "/") {
    throw new Error("Monitor requires a fixed HTTPS origin");
  }
  return url.origin;
}

export async function probe(url, expected, fetcher = fetch) {
  try {
    const response = await fetcher(url, {
      redirect: "manual", signal: AbortSignal.timeout(8000),
      headers: { "User-Agent": "Hookstride-Independent-Monitor/1" },
    });
    if (response.status !== 200) {
      await response.body?.cancel();
      return { result: "down", reason: "http_status" };
    }
    if (!expected) {
      await response.body?.cancel();
      return { result: "up", reason: "ok" };
    }
    if (!response.body) return { result: "down", reason: "unexpected_response" };
    const reader = response.body.getReader();
    let length = 0;
    const chunks = [];
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        length += value.byteLength;
        if (length > 2048) return { result: "down", reason: "unexpected_response" };
        chunks.push(value);
      }
    } finally { await reader.cancel(); }
    const bytes = new Uint8Array(length);
    let offset = 0;
    for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
    const body = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
    return body?.status === expected ? { result: "up", reason: "ok" }
      : { result: "down", reason: "unexpected_response" };
  } catch {
    return { result: "down", reason: "connection_or_response_error" };
  }
}
