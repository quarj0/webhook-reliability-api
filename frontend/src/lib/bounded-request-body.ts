export class RequestBodyError extends Error {
  constructor(readonly status: 400 | 408 | 413) {
    super("Invalid, slow or oversized request body.");
  }
}

// Enforce the byte budget before decoding or parsing attacker-controlled JSON.
export async function readBoundedRequestBody(
  request: Request,
  maxBytes: number,
  timeoutMs = 5000,
): Promise<string> {
  const stream = request.body;
  if (!stream) throw new RequestBodyError(400);
  const reader = stream.getReader();
  const declared = request.headers.get("content-length");
  const buffer = new Uint8Array(maxBytes);
  let length = 0;
  let complete = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const deadline = Date.now() + timeoutMs;
  try {
    if (declared !== null && /^\d+$/.test(declared) && Number(declared) > maxBytes)
      throw new RequestBodyError(413);
    while (true) {
      const remaining = deadline - Date.now();
      if (remaining <= 0) throw new RequestBodyError(408);
      // One timer per read, with a shared absolute deadline. Clear it even on EOF.
      const timeout = new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new RequestBodyError(408)), remaining);
      });
      const { done, value } = await Promise.race([reader.read(), timeout]);
      clearTimeout(timer);
      timer = undefined;
      if (done) { complete = true; break; }
      if (value.byteLength > maxBytes - length) throw new RequestBodyError(413);
      buffer.set(value, length);
      length += value.byteLength;
    }
    try {
      return new TextDecoder("utf-8", { fatal: true }).decode(buffer.subarray(0, length));
    } catch { throw new RequestBodyError(400); }
  } finally {
    clearTimeout(timer);
    // Never wait for an untrusted stream's cancellation callback to settle.
    if (!complete) void reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
