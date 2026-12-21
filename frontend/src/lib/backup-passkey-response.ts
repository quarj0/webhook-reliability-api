/** Bound browser exchange payloads; backend remains the cryptographic authority. */
export const recoveryHeaders = { "Cache-Control": "private, no-store" };
export const recoveryId = (value: unknown): value is string =>
  typeof value === "string" && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(value);

export function recoveryRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

export function validCredential(value: unknown): boolean {
  return recoveryRecord(value) && JSON.stringify(value).length <= 64 * 1024;
}

export function backupPasskeyOptions(value: unknown) {
  if (!recoveryRecord(value) || !recoveryId(value.proof_id) || !recoveryRecord(value.publicKey)) return null;
  const key = value.publicKey;
  return typeof key.challenge === "string" && /^[A-Za-z0-9_-]{32,128}$/.test(key.challenge)
    ? { proof_id: value.proof_id, publicKey: key } : null;
}

export function replacementFactor(value: unknown) {
  if (!recoveryRecord(value) || !recoveryId(value.proof_id) || typeof value.secret !== "string" ||
      !/^[A-Z2-7]{20,64}$/.test(value.secret) || typeof value.uri !== "string" ||
      !value.uri.startsWith("otpauth://totp/") || value.uri.length > 512) return null;
  return { proof_id: value.proof_id, secret: value.secret, uri: value.uri };
}

export function replacementCodes(value: unknown) {
  return recoveryRecord(value) && value.sign_in_again === true && Array.isArray(value.recovery_codes) &&
    value.recovery_codes.length === 10 &&
    value.recovery_codes.every(code => typeof code === "string" && /^[a-f0-9]{16}$/.test(code))
    ? { sign_in_again: true, recovery_codes: value.recovery_codes as string[] } : null;
}

export function backupPasskeyList(value: unknown) {
  if (!recoveryRecord(value) || !Array.isArray(value.passkeys) || value.passkeys.length > 5) return null;
  const keys = [];
  for (const item of value.passkeys) {
    if (!recoveryRecord(item) || !recoveryId(item.id) || typeof item.created_at !== "string" ||
      !(item.last_used_at === null || typeof item.last_used_at === "string")) return null;
    keys.push({ id: item.id, created_at: item.created_at, last_used_at: item.last_used_at });
  }
  return { available: true, passkeys: keys };
}
