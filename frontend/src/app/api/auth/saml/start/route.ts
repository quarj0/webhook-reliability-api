import { NextRequest, NextResponse } from "next/server";
import { companyDomain } from "@/lib/saml-domain";

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

export async function GET(request: NextRequest) {
  const query = request.nextUrl.searchParams;
  const workspace = query.get("workspace") ?? "";
  const domain = companyDomain(query.get("domain") ?? "");
  if (query.size !== 1 || (!domain && !uuid.test(workspace))) {
    return NextResponse.json({ detail: "Enterprise SSO is unavailable." }, { status: 400, headers: { "Cache-Control": "no-store" } });
  }
  try {
    const backend = new URL(process.env.HOOKSTRIDE_BACKEND_ORIGIN ?? "");
    if (backend.protocol !== "https:" || backend.username || backend.password) throw new Error();
    const target = domain ? new URL("/control/v2/auth/saml/discover/", backend.origin) :
      new URL("/control/v2/auth/saml/" + workspace.toLowerCase() + "/start/", backend.origin);
    if (domain) target.searchParams.set("domain", domain);
    const response = NextResponse.redirect(target, 302);
    response.headers.set("Cache-Control", "no-store");
    response.headers.set("Referrer-Policy", "no-referrer");
    return response;
  } catch {
    return NextResponse.json({ detail: "Enterprise SSO is unavailable." }, { status: 503 });
  }
}
