import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { isDeliveryID } from "@/lib/activity-read";
import { sessionToken, validRequestOrigin } from "@/lib/session";

export async function PATCH(request: NextRequest, context: {params: Promise<{projectId:string}>}) {
  if (!validRequestOrigin(request)) return NextResponse.json({detail:"Invalid origin."},{status:403});
  const {projectId} = await context.params;
  if (!isDeliveryID(projectId)) return NextResponse.json({detail:"Invalid project."},{status:400});
  const token = await sessionToken();
  if (!token) return NextResponse.json({detail:"Not authenticated."},{status:401});
  const body = await request.json().catch(()=>null);
  if (typeof body?.enabled !== "boolean" || (body.destination_id !== undefined && !isDeliveryID(body.destination_id))) {
    return NextResponse.json({detail:"Invalid recovery preference."},{status:400});
  }
  try {
    const response = await djangoFetch("/control/v1/projects/"+projectId+"/recovery-settings/",{
      method:"PATCH",body:JSON.stringify({enabled:body.enabled,...(body.destination_id?{destination_id:body.destination_id}:{})}),
    },token);
    return NextResponse.json(await readResponse(response),{status:response.status,headers:{"Cache-Control":"private, no-store"}});
  } catch {
    return NextResponse.json({detail:"Recovery service unavailable."},{status:503});
  }
}
