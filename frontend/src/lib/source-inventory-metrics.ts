// Scope is enforced by the BFF/backend. Unknown measurements must never be
// converted to zero or to counts inferred from a partial route inventory.
export function sourceMetric(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0
    ? value : null;
}

export function displaySourceMetric(value: unknown): number | "—" {
  return sourceMetric(value) ?? "—";
}

export function compareSourceMetricsDescending(a: unknown, b: unknown): number {
  const left = sourceMetric(a), right = sourceMetric(b);
  if (left === null) return right === null ? 0 : 1;
  if (right === null) return -1;
  return right - left;
}

// Only recognize the published configuration enum. Neither a raw provider
// label nor receipt volume establishes which verifier has been configured.
const sourceVerificationLabels = {
  timestamp_hmac_sha256: "Timestamped HMAC-SHA256",
  hmac_sha256: "HMAC-SHA256",
  paystack_hmac_sha512: "Paystack HMAC-SHA512",
  sumsub_digest: "Sumsub payload digest",
  standard_webhooks: "Standard Webhooks signature",
} as const;

export function sourceVerificationScheme(value: unknown): keyof typeof sourceVerificationLabels | null {
  return typeof value === "string" && Object.hasOwn(sourceVerificationLabels, value)
    ? value as keyof typeof sourceVerificationLabels : null;
}

export function sourceVerificationDisplay(scheme: unknown): string {
  const recognized = sourceVerificationScheme(scheme);
  return recognized ? sourceVerificationLabels[recognized] : "—";
}
