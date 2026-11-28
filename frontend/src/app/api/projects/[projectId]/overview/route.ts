import { NextResponse } from "next/server";

import { readDeliveryMetrics } from "@/lib/delivery-metrics";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { DeliveryEvent, PageResult, Usage } from "@/lib/types";

const headers = { "Cache-Control": "private, no-store" };

// The overview polls only while its tab is visible. Both reads use the same
// authenticated, project-scoped Control API token; no credentials reach JS.
export async function GET(
  _request: Request,
  context: { params: Promise<{ projectId: string }> },
) {
  const { projectId } = await context.params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId))
    return NextResponse.json(
      { detail: "Invalid project ID." },
      { status: 400, headers },
    );

  const token = await sessionToken();
  if (!token)
    return NextResponse.json(
      { detail: "Not authenticated." },
      { status: 401, headers },
    );

  const root = "/control/v1/projects/" + projectId + "/";
  try {
    const [usageResponse, eventsResponse, metricsResponse] = await Promise.all([
      djangoFetch(root + "usage/", {}, token),
      djangoFetch(root + "events/?page_size=6", {}, token),
      djangoFetch(root + "delivery-metrics/?days=1", {}, token).catch(
        () => null,
      ),
    ]);

    if (usageResponse.status === 401 || eventsResponse.status === 401)
      return NextResponse.json(
        { detail: "Not authenticated." },
        { status: 401, headers },
      );

    if (!usageResponse.ok || !eventsResponse.ok)
      return NextResponse.json(
        { detail: "Delivery overview temporarily unavailable." },
        {
          status:
            usageResponse.status === 403 || eventsResponse.status === 403
              ? 403
              : 503,
          headers,
        },
      );

    const [usage, events] = await Promise.all([
      usageResponse.json() as Promise<Usage>,
      eventsResponse.json() as Promise<PageResult<DeliveryEvent>>,
    ]);
    if (!usage?.current || !Array.isArray(events?.results))
      return NextResponse.json(
        { detail: "Delivery overview temporarily unavailable." },
        { status: 502, headers },
      );

    return NextResponse.json(
      {
        usage,
        events: events.results.slice(0, 6),
        metrics: await readDeliveryMetrics(metricsResponse),
      },
      { headers },
    );
  } catch {
    return NextResponse.json(
      { detail: "Delivery overview temporarily unavailable." },
      { status: 503, headers },
    );
  }
}
