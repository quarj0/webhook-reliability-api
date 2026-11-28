import { NextResponse } from "next/server";

import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export async function GET(
  _request: Request,
  context: { params: Promise<{ projectId: string; eventId: string }> },
) {
  const { projectId, eventId } = await context.params;
  const headers = { "Cache-Control": "private, no-store" };
  const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
  if (!uuid.test(projectId) || !uuid.test(eventId))
    return NextResponse.json(
      { detail: "Invalid project or event." },
      { status: 400, headers },
    );
  const token = await sessionToken();
  if (!token)
    return NextResponse.json(
      { detail: "Not authenticated." },
      { status: 401, headers },
    );
  try {
    const response = await djangoFetch(
      `/control/v1/projects/${projectId}/events/${eventId}/`,
      {},
      token,
    );
    if (!response.ok)
      return NextResponse.json(
        { detail: "Unable to load event details." },
        { status: response.status, headers },
      );
    return NextResponse.json(await response.json(), { headers });
  } catch {
    return NextResponse.json(
      { detail: "Delivery service unavailable." },
      { status: 503, headers },
    );
  }
}
