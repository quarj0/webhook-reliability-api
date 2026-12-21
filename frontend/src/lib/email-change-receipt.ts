export const emailChangeGeneration = /^[a-f0-9]{64}$/;

export function emailChangeReceipt(value: unknown) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const data = value as Record<string, unknown>;
  if (typeof data.pending_email !== "string" || !data.pending_email ||
      typeof data.expires_at !== "string" || !Number.isFinite(Date.parse(data.expires_at)) ||
      typeof data.challenge !== "string" || !emailChangeGeneration.test(data.challenge)) return null;
  return { pending_email: data.pending_email, expires_at: data.expires_at, challenge: data.challenge };
}

export function emailChangeError(value: unknown) {
  const result = { detail: "Email change is temporarily unavailable." };
  if (!value || typeof value !== "object" || Array.isArray(value)) return result;
  const data = value as Record<string, unknown>;
  const detail = [data.detail, ...["email", "code", "challenge"].map(key =>
    Array.isArray(data[key]) ? data[key][0] : null)].find(text => typeof text === "string" && text.length <= 300);
  return { detail: typeof detail === "string" ? detail : result.detail };
}


// A mixed-version backend without generation-bound cancellation must not accept
// new email-code requests or confirmations from the hardened dashboard.
export async function supportsEmailChange(token: string) {
  const { djangoFetch } = await import("./backend");
  const response = await djangoFetch("/control/v2/account/email-change/", { method: "OPTIONS" }, token);
  const methods = (response.headers.get("allow") ?? "").split(",").map(value => value.trim());
  return response.status === 200 && ["GET", "POST", "DELETE"].every(method => methods.includes(method));
}
