import { NextRequest, NextResponse } from "next/server";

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
  "export_type",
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
  const fmt = query.get("export_type") ?? "csv";
  if (fmt !== "csv" && fmt !== "json")
    return NextResponse.json(
      { detail: "Invalid export format." },
      { status: 400 },
    );
  query.set("export_type", fmt);
  try {
    const response = await djangoFetch(
      "/control/v1/projects/" +
        projectId +
        "/events/export/?" +
        query.toString(),
      {},
      token,
    );
    if (!response.ok) {
      return NextResponse.json(
        { detail: "Export unavailable." },
        {
          status: response.status,
          headers: { "Cache-Control": "no-store" },
        },
      );
    }
    const headers = new Headers({
      "Content-Type":
        fmt === "csv" ? "text/csv; charset=utf-8" : "application/json",
      "Content-Disposition": "attachment; filename=hookstride-activity." + fmt,
      "Cache-Control": "private, no-store",
      "X-Content-Type-Options": "nosniff",
    });
    // Preserve the backend's bounded-export indicator: a 2,000-row CSV
    // must not appear to be a complete delivery-history export.
    const truncated = response.headers.get("X-Hookstride-Export-Truncated");
    if (fmt === "csv" && (truncated === "true" || truncated === "false")) {
      headers.set("X-Hookstride-Export-Truncated", truncated);
    }
    return new Response(response.body, { status: 200, headers });
  } catch {
    return NextResponse.json(
      { detail: "Export service unavailable." },
      { status: 503 },
    );
  }
}
