import { NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";
import { emailChangeError, emailChangeGeneration, emailChangeReceipt, supportsEmailChange } from "@/lib/email-change-receipt";

const headers = { "Cache-Control": "private, no-store" };
const invalidReceipt = () => NextResponse.json(
  { detail: "Could not verify the email change receipt." }, { status: 502, headers },
);
const failed = async (backend: Response) => NextResponse.json(
  emailChangeError(await readResponse(backend)), { status: backend.status, headers },
);

export async function GET() {
  const token = await sessionToken();
  if (!token) return NextResponse.json({ detail: "Sign in first." }, { status: 401, headers });
  try {
    const backend = await djangoFetch("/control/v2/account/email-change/", {}, token);
    if (backend.status !== 200) return failed(backend);
    const data = await readResponse(backend);
    if (!data || typeof data !== "object" || !("pending" in data)) return invalidReceipt();
    const pending = data.pending === null ? null : emailChangeReceipt(data.pending);
    if (pending === null && data.pending !== null) return invalidReceipt();
    return NextResponse.json({ pending }, { headers });
  } catch {
    return NextResponse.json({ detail: "Could not load pending email change." }, { status: 503, headers });
  }
}

export async function DELETE(request: Request) {
  if (!validRequestOrigin(request)) return NextResponse.json({ detail: "Invalid origin." }, { status: 403, headers });
  const token = await sessionToken();
  if (!token) return NextResponse.json({ detail: "Sign in first." }, { status: 401, headers });
  const body = await request.json().catch(() => null);
  const challenge = body?.challenge;
  if (!body || Object.keys(body).length !== 1 || typeof challenge !== "string" || !emailChangeGeneration.test(challenge)) {
    return NextResponse.json({ detail: "Invalid email change challenge." }, { status: 400, headers });
  }
  try {
    if (!(await supportsEmailChange(token))) return invalidReceipt();
    const backend = await djangoFetch("/control/v2/account/email-change/", { method: "DELETE", body: JSON.stringify({ challenge }) }, token);
    if (backend.status === 204) return new NextResponse(null, { status: 204, headers });
    return failed(backend);
  } catch {
    return NextResponse.json({ detail: "Could not cancel email change." }, { status: 503, headers });
  }
}

export async function POST(request: Request) {
  if (!validRequestOrigin(request)) {
    return NextResponse.json(
      { detail: "Invalid origin." },
      { status: 403, headers },
    );
  }
  const token = await sessionToken();
  if (!token) {
    return NextResponse.json(
      { detail: "Sign in first." },
      { status: 401, headers },
    );
  }
  const body = (await request.json().catch(() => null)) as {
    email?: unknown;
  } | null;
  if (
    !body || Object.keys(body).length !== 1 || typeof body.email !== "string" ||
    !body.email.trim() ||
    body.email.trim().length > 150
  ) {
    return NextResponse.json(
      { detail: "Enter a valid email address." },
      { status: 400, headers },
    );
  }
  try {
    if (!(await supportsEmailChange(token))) return invalidReceipt();
    const backend = await djangoFetch(
      "/control/v2/account/email-change/",
      {
        method: "POST",
        body: JSON.stringify({ email: body.email.trim() }),
      },
      token,
    );
    if (backend.status !== 202) return failed(backend);
    const receipt = emailChangeReceipt(await readResponse(backend));
    if (!receipt || receipt.pending_email.toLowerCase() !== body.email.trim().toLowerCase()) return invalidReceipt();
    return NextResponse.json(receipt, { status: 202, headers });
  } catch {
    return NextResponse.json(
      { detail: "Could not request email change." },
      { status: 503, headers },
    );
  }
}
