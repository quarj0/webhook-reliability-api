import { NextResponse } from "next/server";
import { publicStatusUrl } from "@/lib/status-origin";

type Status = "operational" | "degraded" | "unavailable";
type Snapshot = { status: Status; checked_at: string };

// This endpoint reports a point-in-time check, not historical uptime.
// Never accept a URL from the caller or expose backend health dependencies.

const CACHE_MS = 20_000;
let last: { value: Snapshot; expires: number } | undefined;
let running: Promise<Snapshot> | undefined;

async function inspect(): Promise<Snapshot> {
  let status: Status = "unavailable";
  const url = publicStatusUrl(
    process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN,
    process.env.HOOKSTRIDE_BACKEND_ORIGIN,
  );
  if (!url) return { status, checked_at: new Date().toISOString() };
  try {
    const response = await fetch(url, {
      headers: { Accept: "application/json" },
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(4_000),
    });
    // Avoid returning backend diagnostics, headers, or response contents.
    const body = await response.text();
    if (body.length <= 2048) {
      const parsed: unknown = JSON.parse(body);
      if (parsed && typeof parsed === "object" && "status" in parsed) {
        if (response.ok && parsed.status === "operational") {
          status = "operational";
        } else if (parsed.status === "degraded" || parsed.status === "not_ready") {
          status = "degraded";
        }
      }
    }
  } catch {
    // An unreachable API should not be described as operational.
  }
  return { status, checked_at: new Date().toISOString() };
}

export async function GET() {
  const now = Date.now();
  if (!last || last.expires <= now) {
    running ??= inspect().then((value) => {
      last = { value, expires: Date.now() + CACHE_MS };
      return value;
    }).finally(() => { running = undefined; });
    await running;
  }
  return NextResponse.json(last!.value, {
    headers: { "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" },
  });
}
