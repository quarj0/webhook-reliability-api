import { NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export const dynamic = "force-dynamic";
const headers = {"Cache-Control":"private, no-store"};

export async function GET() {
  try {
    const token = await sessionToken();
    if (!token) return NextResponse.json({announcements:[]}, {status:401, headers});
    const response = await djangoFetch("/control/v1/support/announcements/", {}, token);
    return NextResponse.json(await readResponse(response), {status:response.status, headers});
  } catch {
    return NextResponse.json({announcements:[]}, {status:503, headers});
  }
}
