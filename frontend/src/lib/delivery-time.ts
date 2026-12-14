/** Time between acceptance and delivery, e.g. "840 ms", "1.2 s", "4 min". "—" if not delivered. */
export function deliveryTimeLabel(
  createdAt: string,
  deliveredAt: string | null,
): string {
  if (!deliveredAt) return "—";
  const ms = Date.parse(deliveredAt) - Date.parse(createdAt);
  if (!Number.isFinite(ms) || ms < 0) return "—";
  if (ms < 1000) return Math.round(ms) + " ms";
  if (ms < 60_000) return (ms / 1000).toFixed(1) + " s";
  if (ms < 3_600_000) return Math.round(ms / 60_000) + " min";
  return (ms / 3_600_000).toFixed(1) + " h";
}
