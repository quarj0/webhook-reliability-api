import { NextRequest, NextResponse } from "next/server";

import { djangoFetch } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

export async function DELETE(
  request: NextRequest,
  context: { params: Promise<{ projectId: string; keyId: string }> },
) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const { projectId, keyId } = await context.params;
  if (![projectId, keyId].every((x) => /^[a-f0-9-]{36}$/i.test(x)))
    return NextResponse.json({ detail: "Invalid ID." }, { status: 400 });
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  try {
    const response = await djangoFetch(
      "/control/v1/projects/" + projectId + "/api-keys/" + keyId + "/",
      { method: "DELETE" },
      token,
    );
    return response.ok
      ? NextResponse.json({ success: true })
      : NextResponse.json(
          { detail: "Could not revoke key." },
          { status: response.status },
        );
  } catch {
    return NextResponse.json(
      { detail: "Backend unavailable." },
      { status: 503 },
    );
  }
}

export async function PATCH(request: NextRequest, context: {params:Promise<{projectId:string;keyId:string}>}) {
  if(!validRequestOrigin(request))return NextResponse.json({detail:"Invalid origin."},{status:403});
  const {projectId,keyId}=await context.params;
  if(![projectId,keyId].every(x=>/^[a-f0-9-]{36}$/i.test(x)))return NextResponse.json({detail:"Invalid ID."},{status:400});
  const token=await sessionToken();
  if(!token)return NextResponse.json({detail:"Not authenticated."},{status:401});
  let body:unknown;
  try{body=await request.json();}catch{return NextResponse.json({detail:"Invalid JSON."},{status:400});}
  try{
    const response=await djangoFetch("/control/v1/projects/"+projectId+"/api-keys/"+keyId+"/",{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)},token);
    return NextResponse.json(await response.json(),{status:response.status,headers:{"Cache-Control":"private, no-store"}});
  }catch{return NextResponse.json({detail:"Backend unavailable."},{status:503});}
}
