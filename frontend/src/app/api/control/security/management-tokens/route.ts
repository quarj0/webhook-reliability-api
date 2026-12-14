import { NextRequest, NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

// Read-only, current-user-scoped proxy. Never returns the raw token value.
export async function GET(request: NextRequest) {
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  const params = new URLSearchParams();
  for (const key of ["page", "page_size"]) {
    const value = request.nextUrl.searchParams.get(key);
    if (value !== null) params.set(key, value.slice(0, 12));
  }
  try {
    const response = await djangoFetch(
      "/control/v1/security/management-tokens/?" + params.toString(),
      {},
      token,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Token history unavailable." },
      { status: 503, headers: { "Cache-Control": "no-store" } },
    );
  }
}
