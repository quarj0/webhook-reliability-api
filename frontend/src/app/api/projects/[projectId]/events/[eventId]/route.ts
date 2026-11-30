import { NextResponse } from "next/server";

import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { parseEventDetail } from "@/lib/activity-read";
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
    const response = await boundedBackendRead(signal => djangoFetch(
      `/control/v1/projects/${projectId}/events/${eventId}/`,
      { signal },
      token,
    ), async result => parseEventDetail(await result.json(), eventId), 5000);
    if (!response?.ok || !response.data)
      return NextResponse.json(
        { detail: "Unable to load event details." },
        { status: response && !response.ok ? response.status : 503, headers },
      );
    return NextResponse.json(response.data, { headers });
  } catch {
    return NextResponse.json(
      { detail: "Delivery service unavailable." },
      { status: 503, headers },
    );
  }
}
