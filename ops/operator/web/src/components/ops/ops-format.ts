export const numFmt = new Intl.NumberFormat("en-GH");
export const ghsFmt = new Intl.NumberFormat("en-GH", {
  style: "currency",
  currency: "GHS",
  currencyDisplay: "code",
});
export const dateFmt = new Intl.DateTimeFormat("en-GH", {
  day: "numeric",
  month: "short",
  timeZone: "UTC",
});
export const timeFmt = new Intl.DateTimeFormat("en-GH", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "UTC",
});
export const shortClock = new Intl.DateTimeFormat("en-GH", {
  hour: "2-digit",
  minute: "2-digit",
  hour12: true,
});

export function formatWait(seconds: number | null): string {
  if (seconds == null) return "Queue clear";
  if (seconds < 60) return `${numFmt.format(seconds)} s`;
  if (seconds < 3600) return `${numFmt.format(Math.floor(seconds / 60))} min`;
  if (seconds < 86400) {
    const h = Math.floor(seconds / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    return `${h}h ${m}m`;
  }
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  return `${d}d ${h}h`;
}

export function csvCell(value: unknown): string {
  const s = String(value ?? "");
  return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

export function nowClock(): string {
  return shortClock.format(new Date());
}

export function nowIsoShort(): string {
  return new Date().toISOString().replace("T", " ").slice(0, 19) + "Z";
}
