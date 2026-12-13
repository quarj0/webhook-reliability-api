import { NextRequest, NextResponse } from "next/server";

import { djangoFetch } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

export async function DELETE(
  request: NextRequest,
  context: { params: Promise<{ projectId: string }> },
) {
  if (!validRequestOrigin(request)) {
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  }
  const { projectId } = await context.params;
  if (!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(projectId)) {
    return NextResponse.json(
      { detail: "Invalid project ID." },
      { status: 400 },
    );
  }
  const token = await sessionToken();
  if (!token) {
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  }

  const body = await request.json().catch(() => null);
  if (typeof body?.confirmation_name !== "string" || !body.confirmation_name) {
    return NextResponse.json({ detail: "Confirm the project name." }, { status: 400 });
  }
  try {
    const response = await djangoFetch(
      `/control/v1/projects/${projectId}/`,
      { method: "DELETE", body: JSON.stringify({ confirmation_name: body.confirmation_name }) },
      token,
    );
    if (response.status === 204) return new NextResponse(null, { status: 204 });
    if (response.status === 405) {
      return NextResponse.json(
        { detail: "Project deletion is unavailable on this backend." },
        { status: 405 },
      );
    }
    if ([400, 401, 403, 404, 409].includes(response.status)) {
      return NextResponse.json(
        { detail: "You cannot delete this project." },
        { status: response.status },
      );
    }
  } catch {
    // Report backend connectivity failures without exposing backend details.
  }
  return NextResponse.json(
    { detail: "Could not delete the project." },
    { status: 503 },
  );
}
