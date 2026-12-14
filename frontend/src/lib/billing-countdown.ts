/** Calendar-month allowances use UTC regardless of the viewer's time zone. */
export function nextUtcMonth(now: number): number {
  const date = new Date(now);
  return Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 1);
}

export function formatAllowanceCountdown(deadline: number, now: number): string {
  const remaining = deadline - now;
  if (!Number.isFinite(remaining) || remaining <= 0) return "due now";
  const minutes = Math.floor(remaining / 60_000);
  if (minutes < 1) return "in less than a minute";
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  const mins = minutes % 60;
  const parts = [
    days ? days + (days === 1 ? " day" : " days") : "",
    hours ? hours + (hours === 1 ? " hr" : " hrs") : "",
    !days && mins ? mins + (mins === 1 ? " min" : " mins") : "",
  ].filter(Boolean);
  return "in " + parts.join(" ");
}
