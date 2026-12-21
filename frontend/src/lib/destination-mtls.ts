/** Metadata only. Never relay raw certificates or private key fields from a backend response. */
export type DestinationMTLSMetadata = {
  entitled: boolean;
  state: "not_configured" | "prepared" | "revoked" | "expired" | "receiver_changed";
  required: boolean;
  activation_available: false;
  delivery_authentication_enforced: false;
  fingerprint: string | null;
  valid_until: string | null;
  updated_at: string | null;
};

const states = ["not_configured", "prepared", "revoked", "expired", "receiver_changed"];
const date = (value: unknown): value is string | null =>
  value === null || (typeof value === "string" && Number.isFinite(Date.parse(value)));

export function parseDestinationMTLS(value: unknown): DestinationMTLSMetadata | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  if (typeof v.entitled !== "boolean" || typeof v.state !== "string" || !states.includes(v.state) ||
      (v.required !== undefined && typeof v.required !== "boolean") ||
      v.activation_available !== false || v.delivery_authentication_enforced !== false ||
      !(v.fingerprint === null || (typeof v.fingerprint === "string" && /^[a-f0-9]{64}$/.test(v.fingerprint))) ||
      !date(v.valid_until) || !date(v.updated_at) ||
      (v.state !== "not_configured" && (v.fingerprint === null || v.valid_until === null))) return null;

  return {
    entitled: v.entitled, state: v.state as DestinationMTLSMetadata["state"],
    required: v.required === true, activation_available: false, delivery_authentication_enforced: false,
    fingerprint: v.fingerprint, valid_until: v.valid_until, updated_at: v.updated_at,
  };
}
