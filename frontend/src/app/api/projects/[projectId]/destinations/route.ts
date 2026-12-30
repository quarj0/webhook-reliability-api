import { NextRequest, NextResponse } from "next/server";

import { destinationPageNumber, parseDestinationPage, parseDestinationCapacity } from "@/lib/destination-pages";
import { djangoFetch, readResponse } from "@/lib/backend";
import { readProjectRecovery } from "@/lib/project-recovery-read";
import { sessionToken, validRequestOrigin } from "@/lib/session";

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ projectId: string }> },
) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const { projectId } = await context.params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId))
    return NextResponse.json({ detail: "Invalid project." }, { status: 400 });
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  let body: { name?: string; url?: string; delivery_contract?: unknown; auto_replay_enabled?: unknown };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid JSON." }, { status: 400 });
  }
  if (
    !body || typeof body !== "object" || Array.isArray(body) ||
    typeof body.name !== "string" ||
    !body.name.trim() ||
    body.name.length > 120 ||
    typeof body.url !== "string" ||
    !body.url.startsWith("https://") ||
    body.url.length > 500
  ) {
    return NextResponse.json(
      { detail: "A name and HTTPS destination URL are required." },
      { status: 400 },
    );
  }
  if (body.delivery_contract !== undefined && (!body.delivery_contract || typeof body.delivery_contract !== "object" || Array.isArray(body.delivery_contract))) {
    return NextResponse.json({ detail: "Invalid delivery contract." }, { status: 400 });
  }
  if (body.auto_replay_enabled !== undefined) {
    if (typeof body.auto_replay_enabled !== "boolean")
      return NextResponse.json({ detail: "Invalid automatic replay preference." }, { status: 400 });
    const recovery = await readProjectRecovery(projectId, token).catch(() => null);
    if (!recovery?.included || !recovery.available)
      return NextResponse.json({ detail: "Automatic replay settings are unavailable for destination creation." }, { status: 400 });
  }
  try {
    const response = await djangoFetch(
      "/control/v2/projects/" + projectId + "/destinations/",
      {
        method: "POST",
        body: JSON.stringify({ name: body.name.trim(), url: body.url.trim(),
          ...(body.delivery_contract !== undefined ? { delivery_contract: body.delivery_contract } : {}),
          ...(typeof body.auto_replay_enabled === "boolean" ? { auto_replay_enabled: body.auto_replay_enabled } : {}) }),
        signal: AbortSignal.timeout(10000),
      },
      token,
    );
    const upstream = await readResponse(response);
    const capacityDenied = response.status === 403 && upstream && typeof upstream === "object" &&
      "code" in upstream && upstream.code === "PROJECT_DESTINATION_LIMIT";
    const result = capacityDenied
      ? { detail: "This project has reached its active destination limit. Pause another destination before activating a new one.", code: "PROJECT_DESTINATION_LIMIT" }
      : response.ok || body.delivery_contract === undefined ? upstream : { detail: "Destination configuration rejected." };
    return NextResponse.json(result, {
      status: response.status,
      headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Destination service unavailable." },
      { status: 503 },
    );
  }
}

const listHeaders = { "Cache-Control": "private, no-store" };

// Reuse the existing scoped control API. No arbitrary upstream URL, page
// size, filter, or token is supplied by the browser.
export async function GET(request: NextRequest, context: { params: Promise<{ projectId: string }> }) {
  const { projectId } = await context.params;
  const query = request.nextUrl.searchParams;
  const raw = query.get("page");
  const page = destinationPageNumber(raw);
  if (!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(projectId) ||
      raw !== String(page) || query.getAll("page").length !== 1 ||
      [...query.keys()].some(key => key !== "page")) {
    return NextResponse.json({ detail: "Invalid destination page." }, { status: 400, headers: listHeaders });
  }
  const token = await sessionToken();
  if (!token) return NextResponse.json({ detail: "Not authenticated." }, { status: 401, headers: listHeaders });
  try {
    const response = await djangoFetch("/control/v2/projects/" + projectId + "/destinations/?page=" + page,
      { signal: AbortSignal.timeout(4000) }, token);
    if (!response.ok) {
      const status = [401, 403, 404, 429].includes(response.status) ? response.status : 503;
      return NextResponse.json({ detail: "Destination page unavailable." }, { status, headers: listHeaders });
    }
    const data = parseDestinationPage(await response.json(), page);
    if (data) {
      const capacity = parseDestinationCapacity(response.headers);
      return NextResponse.json(data, { headers: {
        ...listHeaders,
        ...(capacity ? {
          "X-Hookstride-Active-Destination-Count": String(capacity.active),
          "X-Hookstride-Active-Destination-Limit": String(capacity.limit),
        } : {}),
      } });
    }
  } catch {
    // No raw upstream error or response body is exposed.
  }
  return NextResponse.json({ detail: "Destination page unavailable." }, { status: 503, headers: listHeaders });
}
