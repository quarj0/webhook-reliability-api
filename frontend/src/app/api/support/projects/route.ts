import { NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export const dynamic = "force-dynamic";

type Project = {
  id: string;
  name: string;
  account_name: string;
  is_active: boolean;
};

export async function GET() {
  const token = await sessionToken();
  if (!token) {
    return NextResponse.json(
      { detail: "Sign in to choose a project." },
      { status: 401, headers: { "Cache-Control": "no-store" } },
    );
  }
  try {
    const response = await djangoFetch("/control/v1/projects/", {}, token);
    if (!response.ok) {
      return NextResponse.json(await readResponse(response), {
        status: response.status,
        headers: { "Cache-Control": "private, no-store" },
      });
    }
    const data: unknown = await response.json();
    if (!Array.isArray(data)) {
      return NextResponse.json(
        { detail: "Could not load accessible projects." },
        { status: 502, headers: { "Cache-Control": "no-store" } },
      );
    }
    const projects: Project[] = data
      .filter(
        (item): item is Record<string, unknown> =>
          Boolean(item) && typeof item === "object" && !Array.isArray(item),
      )
      .filter(
        (item) =>
          typeof item.id === "string" &&
          /^[0-9a-f-]{36}$/i.test(item.id) &&
          typeof item.name === "string" &&
          typeof item.account_name === "string",
      )
      .map((item) => ({
        id: item.id as string,
        name: String(item.name).slice(0, 120),
        account_name: String(item.account_name).slice(0, 120),
        is_active: item.is_active === true,
      }));
    return NextResponse.json(
      { projects },
      {
        headers: { "Cache-Control": "private, no-store" },
      },
    );
  } catch {
    return NextResponse.json(
      { detail: "Project selection is temporarily unavailable." },
      { status: 503, headers: { "Cache-Control": "no-store" } },
    );
  }
}
