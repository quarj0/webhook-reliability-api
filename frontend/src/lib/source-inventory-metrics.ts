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
