import { PROBE_TYPE } from "./receiver-verification.mjs";

const encoder = new TextEncoder();
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

function decodeBase64(value, minimum, maximum) {
  if (typeof value !== "string" || value.length > Math.ceil(maximum / 3) * 4 ||
      !/^[A-Za-z0-9+/]+={0,2}$/.test(value)) return null;
  try {
    const raw = atob(value);
    if (raw.length < minimum || raw.length > maximum || btoa(raw) !== value) return null;
    return Uint8Array.from(raw, char => char.charCodeAt(0));
  } catch { return null; }
}

export async function verifyStandardDelivery(secret, headers, bytes, now = Date.now()) {
  if (typeof secret !== "string" || !secret.startsWith("whsec_") || bytes.byteLength > 16384) return null;
  const rawKey = decodeBase64(secret.slice(6), 24, 64);
  const id = headers.get("Webhook-Id") || "";
  const stamp = headers.get("Webhook-Timestamp") || "";
  const signatures = headers.get("Webhook-Signature") || "";
  if (!rawKey || !uuid.test(id) || !/^[0-9]{1,12}$/.test(stamp) ||
      Math.abs(now / 1000 - Number(stamp)) > 300 || !signatures || signatures.length > 4096) return null;

  // Headers merges duplicate field lines with commas. Require exact entries so
  // a merged duplicate or ambiguous delimiter fails closed. Multiple valid
  // signatures may be present for emitter key rotation.
  const entries = signatures.split(/ +/);
  if (entries.length > 32) return null;
  const candidates = [];
  for (const entry of entries) {
    const match = /^v1,([A-Za-z0-9+/]+={0,2})$/.exec(entry);
    const signature = match && decodeBase64(match[1], 32, 32);
    if (!signature) return null;
    candidates.push(signature);
  }
  const prefix = encoder.encode(id + "." + stamp + ".");
  const signed = new Uint8Array(prefix.length + bytes.byteLength);
  signed.set(prefix);
  signed.set(bytes, prefix.length);
  const key = await crypto.subtle.importKey("raw", rawKey, { name: "HMAC", hash: "SHA-256" }, false, ["verify"]);
  let verified = false;
  for (const candidate of candidates) {
    if (await crypto.subtle.verify("HMAC", key, candidate, signed)) verified = true;
  }
  if (!verified) return null;
  try {
    const event = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
    if (event?.id !== id || event.type !== PROBE_TYPE ||
        !event.data || event.data.synthetic !== true || !/^[0-9a-f]{32}$/.test(event.data.probe_id)) return null;
    const scenario = event.data.scenario || "success";
    if (!["success", "retry_once", "rate_limit_once", "permanent_failure"].includes(scenario)) return null;
    return { probe_id: event.data.probe_id, event_id: event.id, scenario };
  } catch { return null; }
}
