import { NextResponse } from "next/server";

type ProbeName = "frontend" | "api" | "readiness" | "delivery";
type State = "up" | "down" | "unknown";
type Probe = {
  current: State;
  coverage_percent: number;
  availability_percent: number | null;
};
type Incident = {
  service: ProbeName;
  opened_at: string;
  resolved_at: string | null;
};

const names: ProbeName[] = ["frontend", "api", "readiness", "delivery"];
const nameSet = new Set(names);
const noStore = { "Cache-Control": "public, max-age=0, must-revalidate" };

function unavailable() {
  return NextResponse.json(
    { available: false, checked_at: null, services: {}, incidents: [] },
    { status: 200, headers: noStore },
  );
}

function validInstant(value: unknown): value is string {
  return (
    typeof value === "string" &&
    value.length <= 35 &&
    Number.isFinite(Date.parse(value))
  );
}

function validPercentage(value: unknown): value is number {
  return (
    typeof value === "number" &&
    Number.isFinite(value) &&
    value >= 0 &&
    value <= 100
  );
}

function sanitize(value: unknown) {
  if (!value || typeof value !== "object") return null;
  const data = value as Record<string, unknown>;
  if (
    data.schema_version !== 1 ||
    data.probe_type !== "external" ||
    data.window_days !== 30 ||
    !validInstant(data.generated_at)
  )
    return null;
  const generatedAt = Date.parse(data.generated_at);
  const delta = Date.now() - generatedAt;
  // Stale, missing or future-dated evidence must never imply uptime.
  if (delta < -60_000 || delta > 15 * 60_000) return null;
  if (!data.services || typeof data.services !== "object") return null;
  const incoming = data.services as Record<string, unknown>;
  const services: Record<string, Probe> = {};
  for (const name of names) {
    const raw = incoming[name];
    if (!raw || typeof raw !== "object") return null;
    const item = raw as Record<string, unknown>;
    if (
      item.current !== "up" &&
      item.current !== "down" &&
      item.current !== "unknown"
    )
      return null;
    if (!validPercentage(item.coverage_percent)) return null;
    const coverage = item.coverage_percent;
    services[name] = {
      current: item.current,
      coverage_percent: coverage,
      availability_percent:
        coverage >= 95 && validPercentage(item.availability_percent)
          ? item.availability_percent
          : null,
    };
  }
  if (!Array.isArray(data.incidents)) return null;
  const incidents: Incident[] = [];
  for (const raw of data.incidents.slice(0, 40)) {
    if (!raw || typeof raw !== "object") continue;
    const row = raw as Record<string, unknown>;
    if (
      typeof row.service !== "string" ||
      !nameSet.has(row.service as ProbeName) ||
      !validInstant(row.opened_at)
    )
      continue;
    const end = row.resolved_at;
    if (end !== null && !validInstant(end)) continue;
    if (Date.parse(row.opened_at) > Date.now() + 60_000) continue;
    if (end !== null && Date.parse(end as string) < Date.parse(row.opened_at))
      continue;
    incidents.push({
      service: row.service as ProbeName,
      opened_at: row.opened_at,
      resolved_at: end as string | null,
    });
  }
  return {
    available: true,
    checked_at: data.generated_at,
    services,
    incidents,
  };
}

export async function GET() {
  const configured = process.env.HOOKSTRIDE_MONITOR_PUBLIC_REPORT_URL;
  if (!configured) return unavailable();
  let url: URL;
  try {
    url = new URL(configured);
    if (
      url.protocol !== "https:" ||
      url.username ||
      url.password ||
      url.search ||
      url.hash
    )
      return unavailable();
  } catch {
    return unavailable();
  }
  try {
    const response = await fetch(url, {
      method: "GET",
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.timeout(4500),
    });
    if (!response.ok || !response.headers.get("content-type")?.includes("json"))
      return unavailable();
    // Read no more than 100 KiB even if the remote monitor is compromised.
    // Content-Length alone is insufficient because it can be absent or false.
    if (!response.body) return unavailable();
    const reader = response.body.getReader();
    const chunks: Uint8Array[] = [];
    let received = 0;
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      received += value.byteLength;
      if (received > 100_000) {
        await reader.cancel();
        return unavailable();
      }
      chunks.push(value);
    }
    const bytes = new Uint8Array(received);
    let cursor = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, cursor);
      cursor += chunk.byteLength;
    }
    const raw = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    const output = sanitize(JSON.parse(raw));
    if (!output) return unavailable();
    return NextResponse.json(output, { headers: noStore });
  } catch {
    return unavailable();
  }
}
