import { NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const deliveryKey = /^whrks?_[a-f0-9]{16}_[A-Za-z0-9_-]{43}$/;

export async function POST(
  request: Request,
  context: {
    params: Promise<{ projectId: string; destinationId: string }>;
  },
) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const token = await sessionToken();
  if (!token)
    return NextResponse.json(
      { detail: "Sign in to send a test." },
      { status: 401 },
    );

  const { projectId, destinationId } = await context.params;
  const key = request.headers.get("X-Hookstride-Delivery-Key") ?? "";
  const body = (await request.json().catch(() => null)) as {
    request_id?: string;
  } | null;
  if (
    !uuid.test(projectId) ||
    !uuid.test(destinationId) ||
    typeof body?.request_id !== "string" ||
    !uuid.test(body.request_id) ||
    !deliveryKey.test(key)
  ) {
    return NextResponse.json(
      { detail: "Enter a valid project delivery API key." },
      { status: 400 },
    );
  }
  try {
    const response = await djangoFetch(
      `/control/v2/projects/${projectId}/destinations/${destinationId}/go-test/`,
      {
        method: "POST",
        headers: { "X-Hookstride-Delivery-Key": key },
        body: JSON.stringify({ request_id: body.request_id }),
        signal: AbortSignal.timeout(8000),
      },
      token,
    );
    if (response.status === 404)
      return NextResponse.json(
        { detail: "Dashboard tests are unavailable for this destination." },
        { status: 404 },
      );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Test confirmation is unavailable. Retry this test." },
      { status: 503 },
    );
  }
}
