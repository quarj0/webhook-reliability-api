import { NextResponse } from "next/server";
import { resolvePublicStatusTarget } from "@/lib/status-origin";

type Status = "operational" | "degraded" | "unavailable";
type FailureCode =
  | "unrecognized_site"
  | "configuration_mismatch"
  | "backend_request_failed"
  | "backend_response_invalid"
  | "backend_unexpected_status";
type Snapshot = {
  status: Status;
  checked_at: string;
  reason?: FailureCode;
};

// The public response only describes health; it must not expose backend
// addresses, configuration values, response bodies, or dependency details.
const CACHE_MS = 20_000;
const snapshots = new Map<string, { value: Snapshot; expires: number }>();
const inFlight = new Map<string, Promise<Snapshot>>();

const responseHeaders = {
  "Cache-Control": "no-store",
  "X-Content-Type-Options": "nosniff",
  // Confirms that a newly deployed Worker contains the updated probe.
  "X-Hookstride-Status-Route-Version": "4",
};

function unavailable(reason: FailureCode): Snapshot {
  return {
    status: "unavailable",
    checked_at: new Date().toISOString(),
    reason,
  };
}

async function inspect(upstreamUrl: string): Promise<Snapshot> {
  let response: Response;
  try {
    response = await fetch(upstreamUrl, {
      headers: { Accept: "application/json" },
      cache: "no-store",
      // Workers supports only "follow" and "manual"; "error" throws before
      // any request is sent. Inspect redirects ourselves without following.
      redirect: "manual",
      signal: AbortSignal.timeout(4_000),
    });
  } catch {
    console.warn("[hookstride] status probe: backend_request_failed");
    return unavailable("backend_request_failed");
  }

  if (response.status >= 300 && response.status < 400) {
    return unavailable("backend_unexpected_status");
  }
  if (!response.headers.get("content-type")?.includes("application/json")) {
    console.warn("[hookstride] status probe: unexpected_content_type", response.status);
    return unavailable("backend_response_invalid");
  }
  try {
    const raw = await response.text();
    if (raw.length > 2048) return unavailable("backend_response_invalid");
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || !("status" in parsed)) {
      return unavailable("backend_response_invalid");
    }
    const checked_at = new Date().toISOString();
    if (response.ok && parsed.status === "operational") {
      return { status: "operational", checked_at };
    }
    if (parsed.status === "degraded" || parsed.status === "not_ready") {
      return { status: "degraded", checked_at };
    }
    console.warn("[hookstride] status probe: unexpected_status", response.status);
    return unavailable("backend_unexpected_status");
  } catch {
    console.warn("[hookstride] status probe: invalid_backend_response");
    return unavailable("backend_response_invalid");
  }
}

export async function GET(request: Request) {
  let requestHostname: string | null = null;
  try {
    requestHostname = new URL(request.url).hostname;
  } catch {
    // Vinext may use an internal URL; known Worker bindings still select a
    // safe target. No caller-provided URL is used as a backend origin.
  }

  const target = resolvePublicStatusTarget({
    requestHostname,
    hostHeader: request.headers.get("host"),
    configuredSiteOrigin: process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN,
    configuredBackendOrigin: process.env.HOOKSTRIDE_BACKEND_ORIGIN,
  });
  if (target.code !== "ready") {
    console.warn("[hookstride] status probe:", target.code);
    return NextResponse.json(unavailable(target.code), {
      headers: responseHeaders,
    });
  }

  const cached = snapshots.get(target.url);
  if (cached && cached.expires > Date.now()) {
    return NextResponse.json(cached.value, { headers: responseHeaders });
  }

  let pending = inFlight.get(target.url);
  if (!pending) {
    pending = inspect(target.url)
      .then((value) => {
        snapshots.set(target.url!, {
          value,
          expires: Date.now() + CACHE_MS,
        });
        return value;
      })
      .finally(() => {
        inFlight.delete(target.url!);
      });
    inFlight.set(target.url, pending);
  }
  return NextResponse.json(await pending, { headers: responseHeaders });
}
