import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import { ticketReference } from "@/lib/support-ticket";

export const dynamic = "force-dynamic";

export async function GET(request: NextRequest) {
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Sign in required." }, { status: 401 });
  const page = request.nextUrl.searchParams.get("page") ?? "1";
  const status = request.nextUrl.searchParams.get("status") ?? "";
  const rawReference = request.nextUrl.searchParams.get("reference");
  const reference = ticketReference(rawReference);
  if (
    !/^[1-9][0-9]{0,5}$/.test(page) ||
    (rawReference !== null && !reference) ||
    (status && !["open", "in_progress", "resolved", "closed"].includes(status))
  ) {
    return NextResponse.json(
      { detail: "Invalid ticket query." },
      { status: 400 },
    );
  }
  const query = new URLSearchParams({ page });
  if (status) query.set("status", status);
  if (reference) query.set("reference", reference);
  try {
    const response = await djangoFetch(
      "/control/v1/support/admin/tickets/?" + query.toString(),
      {},
      token,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Support inbox unavailable." },
      { status: 503 },
    );
  }
}
