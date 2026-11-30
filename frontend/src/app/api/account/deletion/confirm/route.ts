import { cookies } from "next/headers";
import { NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import {
  SESSION_COOKIE,
  sessionToken,
  validRequestOrigin,
} from "@/lib/session";
import {
  ERASURE_BROWSER_COOKIE,
  erasureCookieOptions,
} from "@/lib/account-erasure-cookie";

export async function POST(request: Request) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const session = await sessionToken();
  const browser = (await cookies()).get(ERASURE_BROWSER_COOKIE)?.value;
  if (!session || !browser) {
    return NextResponse.json(
      { detail: "Open the link in the original signed-in browser." },
      { status: 403 },
    );
  }
  const body = await request.json().catch(() => null);
  if (
    typeof body?.token !== "string" ||
    !/^[A-Za-z0-9_-]{43}$/.test(body.token)
  ) {
    return NextResponse.json(
      { detail: "Open a valid deletion link from your email." },
      { status: 400 },
    );
  }
  try {
    const backend = await djangoFetch(
      "/control/v1/account/deletion/confirm/",
      {
        method: "POST",
        body: JSON.stringify({ browser, token: body.token }),
      },
      session,
    );
    const response = NextResponse.json(await readResponse(backend), {
      status: backend.status,
      headers: { "Cache-Control": "no-store" },
    });
    if (backend.status === 202) {
      response.cookies.set(ERASURE_BROWSER_COOKIE, "", {
        ...erasureCookieOptions,
        maxAge: 0,
      });
      response.cookies.set(SESSION_COOKIE, "", {
        path: "/",
        httpOnly: true,
        secure: process.env.NODE_ENV === "production",
        maxAge: 0,
      });
    }
    return response;
  } catch {
    return NextResponse.json(
      { detail: "Could not confirm account deletion." },
      { status: 503 },
    );
  }
}
