import { NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export const dynamic = "force-dynamic";
export async function GET() {
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Sign in first." }, { status: 401 });
  try {
    const response = await djangoFetch(
      "/control/v1/support/workspaces/",
      {},
      token,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Could not load workspaces." },
      { status: 503 },
    );
  }
}
