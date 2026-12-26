import type { ReactNode } from "react";

// A reproducible display timezone keeps render/hydration and shared delivery
// diagnostics consistent across regions. Calendar dates are not shifted.
const calendar = new Intl.DateTimeFormat("en-GB", {day:"numeric",month:"short",year:"numeric",timeZone:"UTC"});
const instant = new Intl.DateTimeFormat("en-GB", {day:"numeric",month:"short",year:"numeric",hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23",timeZone:"UTC",timeZoneName:"short"});
const calendarPattern=/^\d{4}-\d{2}-\d{2}$/;
const instantPattern=/^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;
const clockPattern=/^(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?$/;

function parsed(value: unknown) {
  if (typeof value!=="string") return null;
  if (clockPattern.test(value)) return { label:value, title:"Time only; no timezone recorded", raw:value };
  if (!calendarPattern.test(value) && !instantPattern.test(value)) return null;
  const day=value.slice(0,10);
  const dayValue=new Date(day+"T00:00:00Z");
  if (!Number.isFinite(dayValue.valueOf()) || dayValue.toISOString().slice(0,10)!==day) return null;
  const date=new Date(value);
  if (!Number.isFinite(date.valueOf())) return null;
  return calendarPattern.test(value)
    ? {label:calendar.format(date),title:value+" (calendar date)",raw:value}
    : {label:instant.format(date),title:value+" (displayed in UTC)",raw:value};
}
export function formatDashboardDate(value:unknown, fallback="—"):string {
  return parsed(value)?.label ?? fallback;
}
export function DashboardDate({value,fallback="—",className}:{value:unknown;fallback?:ReactNode;className?:string}) {
  const date=parsed(value);
  return date?<time className={className} dateTime={date.raw} title={date.title}>{date.label}</time>:<>{fallback}</>;
}
