import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { isDeliveryID } from "@/lib/activity-read";
import { sessionToken, validRequestOrigin } from "@/lib/session";

export async function POST(request: NextRequest, context: {params: Promise<{projectId: string}>}) {
  if (!validRequestOrigin(request)) return NextResponse.json({detail:"Invalid origin."},{status:403});
  const {projectId} = await context.params;
  if (!isDeliveryID(projectId)) return NextResponse.json({detail:"Invalid project."},{status:400});
  const token = await sessionToken();
  if (!token) return NextResponse.json({detail:"Not authenticated."},{status:401});
  const body = await request.json().catch(()=>null);
  if (!isDeliveryID(body?.request_id) || !Array.isArray(body?.event_ids) || body.event_ids.length < 1 || body.event_ids.length > 100 || !body.event_ids.every(isDeliveryID) || new Set(body.event_ids).size !== body.event_ids.length) {
    return NextResponse.json({detail:"Select between 1 and 100 unique events."},{status:400});
  }
  try {
    const response = await djangoFetch("/control/v1/projects/"+projectId+"/events/bulk-replay/", {method:"POST",body:JSON.stringify({request_id:body.request_id,event_ids:body.event_ids})}, token);
    return NextResponse.json(await readResponse(response),{status:response.status,headers:{"Cache-Control":"private, no-store"}});
  } catch {
    return NextResponse.json({detail:"Bulk replay result could not be confirmed."},{status:503});
  }
}
