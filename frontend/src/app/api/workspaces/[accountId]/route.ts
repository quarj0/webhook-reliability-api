import { NextRequest, NextResponse } from "next/server";
import { djangoFetch } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

async function mutate(request: NextRequest, context: { params: Promise<{ accountId: string }> }) {
  if (!validRequestOrigin(request)) return NextResponse.json({detail:"Invalid origin."},{status:403});
  const {accountId} = await context.params;
  if (!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(accountId)) return NextResponse.json({detail:"Invalid workspace."},{status:400});
  const token = await sessionToken();
  if (!token) return NextResponse.json({detail:"Not authenticated."},{status:401});
  const input = await request.json().catch(() => null);
  const key = request.method === "PATCH" ? "name" : "confirmation_name";
  if (typeof input?.[key] !== "string" || input[key].length > 120 || !input[key]) return NextResponse.json({detail:"Enter a valid workspace name."},{status:400});
  try {
    const response = await djangoFetch("/control/v1/workspaces/" + accountId + "/", {method:request.method,body:JSON.stringify({[key]:input[key]})}, token);
    if (response.status === 204) return new NextResponse(null,{status:204});
    const result = await response.json().catch(() => ({detail:"Workspace service unavailable."}));
    return NextResponse.json(result,{status:response.status});
  } catch {
    return NextResponse.json({detail:"Workspace service unavailable."},{status:503});
  }
}
export const PATCH = mutate;
export const DELETE = mutate;
