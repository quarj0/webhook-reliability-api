const encoder = new TextEncoder();
export const PROBE_TYPE = "hookstride.synthetic.delivery";

async function key(value) {
  return crypto.subtle.importKey("raw", encoder.encode(value), { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
}

export async function authorized(header, token) {
  if (!token || token.length < 32 || !header || header.length > 512) return false;
  const secret = await key(token);
  const expected = await crypto.subtle.sign("HMAC", secret, encoder.encode("Bearer " + token));
  return crypto.subtle.verify("HMAC", secret, expected, encoder.encode(header));
}

export async function verifyDelivery(secret, headers, bytes, now = Date.now()) {
  if (!secret || secret.length < 32 || bytes.byteLength > 16384) return null;
  const stamp = headers.get("X-Webhook-Timestamp") || "";
  const signature = headers.get("X-Webhook-Signature") || "";
  if (!/^[0-9]{1,12}$/.test(stamp) || Math.abs(now / 1000 - Number(stamp)) > 300 || !/^v1=[a-f0-9]{64}$/.test(signature)) return null;
  const prefix = encoder.encode(stamp + ".");
  const signed = new Uint8Array(prefix.length + bytes.byteLength);
  signed.set(prefix); signed.set(bytes, prefix.length);
  const digest = Uint8Array.from(signature.slice(3).match(/../g), hex => parseInt(hex, 16));
  if (!await crypto.subtle.verify("HMAC", await key(secret), digest, signed)) return null;
  try {
    const event = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
    const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
    if (!uuid.test(event?.id) || event.type !== PROBE_TYPE ||
        headers.get("X-Webhook-Id") !== event.id || headers.get("X-Webhook-Event") !== PROBE_TYPE ||
        !event.data || event.data.synthetic !== true || !/^[0-9a-f]{32}$/.test(event.data.probe_id)) return null;
    // Store only probe identifiers and attempt metadata, never received payloads.
    const scenario = event.data.scenario || "success";
    if (!["success", "retry_once", "rate_limit_once", "permanent_failure"].includes(scenario)) return null;
    return { probe_id: event.data.probe_id, event_id: event.id, scenario };
  } catch { return null; }
}

export async function boundedBody(request) {
  if (!request.body || Number(request.headers.get("Content-Length")) > 16384) return null;
  const reader = request.body.getReader();
  const chunks = [];
  let length = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      length += value.byteLength;
      if (length > 16384) return null;
      chunks.push(value);
    }
  } finally { await reader.cancel(); }
  const result = new Uint8Array(length);
  let offset = 0;
  for (const value of chunks) { result.set(value, offset); offset += value.byteLength; }
  return result;
}
