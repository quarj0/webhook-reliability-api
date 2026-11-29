import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

export const dynamic = "force-dynamic";

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  if (!request.headers.get("content-type")?.startsWith("application/json"))
    return NextResponse.json({ detail: "Expected JSON." }, { status: 415 });
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Sign in first." }, { status: 401 });
  let body: string;
  try {
    body = await request.text();
    if (body.length > 10000)
      return NextResponse.json(
        { detail: "Action is too large." },
        { status: 413 },
      );
    const data = JSON.parse(body) as Record<string, unknown>;
    if (
      !data ||
      typeof data !== "object" ||
      Array.isArray(data) ||
      !(
        (data.action === "project.create" && data.project_id === null) ||
        (typeof data.project_id === "string" &&
          /^[0-9a-f-]{36}$/i.test(data.project_id))
      ) ||
      typeof data.approval_id !== "string" ||
      !/^[0-9a-f-]{36}$/i.test(data.approval_id) ||
      typeof data.action !== "string" ||
      !data.payload ||
      typeof data.payload !== "object" ||
      Array.isArray(data.payload)
    )
      return NextResponse.json(
        { detail: "Invalid confirmation." },
        { status: 400 },
      );
  } catch {
    return NextResponse.json(
      { detail: "Invalid confirmation." },
      { status: 400 },
    );
  }
  try {
    const response = await djangoFetch(
      "/control/v1/support/project-actions/confirm/",
      { method: "POST", body },
      token,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Could not confirm the action." },
      {
        status: 503,
        headers: { "Cache-Control": "no-store" },
      },
    );
  }
}
