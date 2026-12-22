/** A consistent, timezone-explicit dashboard display; preserve the original
 * machine-readable timestamp for chronology, validation and copying. */
const display = new Intl.DateTimeFormat("en-GB", {
  day: "2-digit", month: "short", year: "numeric",
  hour: "2-digit", minute: "2-digit", second: "2-digit",
  hourCycle: "h23", timeZone: "UTC",
});

export function DashboardTimestamp({ value, relative }: { value: unknown; relative?: string }) {
  // Do not infer a timezone for unqualified or malformed input.
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d{2}:\d{2})$/i.test(value)) return <>{relative ?? "Not recorded"}</>;
  const instant = new Date(value);
  if (!Number.isFinite(instant.getTime())) return <>{relative ?? "Not recorded"}</>;
  const absolute = display.format(instant) + " UTC";
  return <time dateTime={value} title={instant.toISOString()} aria-label={relative ? `${relative}; ${absolute}` : absolute}>
    {relative ?? absolute}
  </time>;
}
