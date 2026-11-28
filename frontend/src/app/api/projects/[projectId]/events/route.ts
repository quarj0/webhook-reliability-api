import { NextRequest, NextResponse } from "next/server";

import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

const allowed = new Set([
  "q",
  "status",
  "event_type",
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
    if (allowed.has(key) && value.length <= 160 && !query.has(key))
      query.set(key, value);
  }
  try {
    const response = await djangoFetch(
      "/control/v1/projects/" + projectId + "/events/?" + query.toString(),
      {},
      token,
    );
    if (!response.ok)
      return NextResponse.json(
        { detail: "Unable to load events." },
        { status: response.status, headers: { "Cache-Control": "no-store" } },
      );
    return NextResponse.json(await response.json(), {
      headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Activity service unavailable." },
      { status: 503, headers: { "Cache-Control": "no-store" } },
    );
  }
}
