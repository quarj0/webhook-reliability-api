import { NextRequest, NextResponse } from "next/server";

import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { parseEventPage } from "@/lib/activity-read";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import { inspectorFilterValueAllowed } from "@/lib/inspector-search";

const allowed = new Set([
  "q",
  "status",
  "event_type",
  "idempotency_key",
  "endpoint",
  "origin",
  "source_id",
  "http_status",
  "from_date",
  "to_date",
  "page",
  "page_size",
]);

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ projectId: string }> },
) {
  const { projectId } = await context.params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId))
    return NextResponse.json(
      { detail: "Invalid project ID." },
      { status: 400 },
    );
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  const query = new URLSearchParams();
  for (const [key, value] of request.nextUrl.searchParams.entries()) {
    if (!allowed.has(key) || query.has(key)) continue;
    if (!inspectorFilterValueAllowed(key, value))
      return NextResponse.json({ detail: "Invalid delivery filter." }, { status: 400 });
    query.set(key, value);
  }
  try {
    const response = await boundedBackendRead(signal => djangoFetch(
      "/control/v1/projects/" + projectId + "/events/?" + query.toString(),
      { signal },
      token,
    ), async result => parseEventPage(await result.json()), 5000);
    if (!response?.ok || !response.data)
      return NextResponse.json(
        { detail: "Unable to load events." },
        { status: response && !response.ok ? response.status : 503, headers: { "Cache-Control": "no-store" } },
      );
    return NextResponse.json(response.data, {
      headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Activity service unavailable." },
      { status: 503, headers: { "Cache-Control": "no-store" } },
    );
  }
}
