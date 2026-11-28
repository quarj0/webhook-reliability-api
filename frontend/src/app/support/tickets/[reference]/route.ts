import { NextResponse } from "next/server";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import { ticketReference } from "@/lib/support-ticket";

const headers = {
  "Cache-Control": "private, no-store",
  "X-Robots-Tag": "noindex, nofollow",
};

function redirectTo(path: string, query: Record<string, string>) {
  return new NextResponse(null, {
    status: 307,
    headers: { ...headers, Location: path + "?" + new URLSearchParams(query) },
  });
}

export async function GET(
  _request: Request,
  context: { params: Promise<{ reference: string }> },
) {
  const reference = ticketReference((await context.params).reference);
  if (!reference)
    return new NextResponse("Invalid ticket reference.", {
      status: 404,
      headers,
    });

  const token = await sessionToken();
  if (token) {
    try {
      const session = await djangoFetch("/control/v1/me/", {}, token);
      if (session.ok) {
        return redirectTo("/dashboard/support", { reference });
      }
      if (session.status !== 401 && session.status !== 403)
        throw new Error("Session check failed");
    } catch {
      return new NextResponse("Support is temporarily unavailable.", {
        status: 503,
        headers,
      });
    }
  }
  return redirectTo("/login", { next: "/support/tickets/" + reference });
}
