import { NextResponse } from "next/server";

import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { readDeliveryMetrics } from "@/lib/delivery-metrics";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { DeliveryEvent, PageResult, Usage } from "@/lib/types";

const headers = { "Cache-Control": "private, no-store" };

// The overview polls only while its tab is visible. All reads use the same
// authenticated, project-scoped Control API token; no credentials reach JS.
export async function GET(
  request: Request,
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

  const range = new URL(request.url).searchParams.get("days");
  const days = range === "7" || range === "30" ? range : "1";
  const root = "/control/v2/projects/" + projectId + "/";
  try {
    const read = <T,>(path: string, parse: (response: Response) => Promise<T>, timeout: number) =>
      boundedBackendRead(signal => djangoFetch(root + path, { signal }, token), parse, timeout);
    const [usageResponse, eventsResponse, metricsResponse, chartResponse] = await Promise.all([
      read<Usage>("usage/", response => response.json(), 5000),
      read<PageResult<DeliveryEvent>>("events/?page_size=6", response => response.json(), 5000),
      read("delivery-metrics/?days=1", readDeliveryMetrics, 2000),
      days === "1" ? null : read("delivery-metrics/?days=" + days, readDeliveryMetrics, 2000),
    ]);

    if (usageResponse?.status === 401 || eventsResponse?.status === 401)
      return NextResponse.json(
        { detail: "Not authenticated." },
        { status: 401, headers },
      );

    if (!usageResponse?.ok || !eventsResponse?.ok)
      return NextResponse.json(
        { detail: "Delivery overview temporarily unavailable." },
        {
          status:
            usageResponse?.status === 403 || eventsResponse?.status === 403
              ? 403
              : 503,
          headers,
        },
      );

    const usage = usageResponse.data;
    const events = eventsResponse.data;
    if (!usage?.current || !Array.isArray(events?.results))
      return NextResponse.json(
        { detail: "Delivery overview temporarily unavailable." },
        { status: 502, headers },
      );

    return NextResponse.json(
      {
        usage,
        events: events.results.slice(0, 6),
        metrics: metricsResponse?.data ?? null,
        chartMetrics: days === "1" ? metricsResponse?.data ?? null : chartResponse?.data ?? null,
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
