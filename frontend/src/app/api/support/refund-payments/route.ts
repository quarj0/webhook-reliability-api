import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export const dynamic = "force-dynamic";

// Read-only owner-authorized billing history. No Paystack verification or
// payment requests are made when checking refund intake eligibility.
export async function GET(request: NextRequest) {
  const projectId = request.nextUrl.searchParams.get("project_id") || "";
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) {
    return NextResponse.json({ detail: "Choose a project." }, {
      status: 400, headers: { "Cache-Control": "no-store" },
    });
  }
  const token = await sessionToken();
  if (!token) {
    return NextResponse.json({ detail: "Sign in first." }, {
      status: 401, headers: { "Cache-Control": "no-store" },
    });
  }
  try {
    const response = await djangoFetch(
      "/control/v1/projects/" + projectId + "/billing/", {}, token,
    );
    if (!response.ok) {
      return NextResponse.json(await readResponse(response), {
        status: response.status,
        headers: { "Cache-Control": "private, no-store" },
      });
    }
    const data = await readResponse(response) as {
      records?: Array<{ reference: string; status: string;
        amount_minor: number; currency: string }>;
      refunds?: Array<{ payment_reference: string; status: string }>;
    };
    return NextResponse.json({
      records: data.records ?? [],
      refunds: data.refunds ?? [],
    }, { headers: { "Cache-Control": "private, no-store" } });
  } catch {
    return NextResponse.json({ detail: "Could not load billing history." }, {
      status: 503, headers: { "Cache-Control": "no-store" },
    });
  }
}
