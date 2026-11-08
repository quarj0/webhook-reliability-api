import { NextResponse } from "next/server";
import { publicStatusUrlForHostname } from "@/lib/status-origin";

type Status = "operational" | "degraded" | "unavailable";
type Snapshot = { status: Status; checked_at: string };

// Return only the public status classification, never backend diagnostics.
const CACHE_MS = 20_000;
const snapshots = new Map<string, { value: Snapshot; expires: number }>();
const inFlight = new Map<string, Promise<Snapshot>>();
const responseHeaders = {
  "Cache-Control": "no-store",
  "X-Content-Type-Options": "nosniff",
};

function unavailable(): Snapshot {
  return { status: "unavailable", checked_at: new Date().toISOString() };
}

async function inspect(upstreamUrl: string): Promise<Snapshot> {
  try {
    const response = await fetch(upstreamUrl, {
      headers: { Accept: "application/json" },
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(4_000),
    });
    const contentType = response.headers.get("content-type") ?? "";
    if (!contentType.includes("application/json")) {
      console.warn("[hookstride] public status probe: unexpected_content_type");
      return unavailable();
    }
    // The backend /status/ response is a tiny, sanitized JSON document.
    const body = await response.text();
    if (body.length > 2_048) {
      console.warn("[hookstride] public status probe: response_too_large");
      return unavailable();
    }
    const parsed: unknown = JSON.parse(body);
    if (!parsed || typeof parsed !== "object" || !("status" in parsed)) {
      console.warn("[hookstride] public status probe: invalid_response");
      return unavailable();
    }
    if (response.ok && parsed.status === "operational") {
      return { status: "operational", checked_at: new Date().toISOString() };
    }
    if (parsed.status === "degraded" || parsed.status === "not_ready") {
      return { status: "degraded", checked_at: new Date().toISOString() };
    }
    // This does not disclose the API response body or internal dependencies.
    console.warn("[hookstride] public status probe: unexpected_status", response.status);
  } catch {
    console.warn("[hookstride] public status probe: fetch_or_parse_failed");
  }
  return unavailable();
}

export async function GET(request: Request) {
  let url: string | null = null;
  try {
    url = publicStatusUrlForHostname(new URL(request.url).hostname);
  } catch {
    // Invalid request URLs do not select a fallback API.
  }
  if (!url) {
    console.warn("[hookstride] public status probe: unrecognized_site_host");
    return NextResponse.json(unavailable(), { headers: responseHeaders });
  }

  const cached = snapshots.get(url);
  if (cached && cached.expires > Date.now()) {
    return NextResponse.json(cached.value, { headers: responseHeaders });
  }

  let pending = inFlight.get(url);
  if (!pending) {
    pending = inspect(url)
      .then((value) => {
        snapshots.set(url, { value, expires: Date.now() + CACHE_MS });
        return value;
      })
      .finally(() => { inFlight.delete(url); });
    inFlight.set(url, pending);
  }
  return NextResponse.json(await pending, { headers: responseHeaders });
}
