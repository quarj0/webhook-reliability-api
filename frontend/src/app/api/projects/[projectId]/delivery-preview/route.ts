import { readBoundedRequestBody, RequestBodyError } from "@/lib/bounded-request-body";
import { NextRequest,NextResponse } from "next/server";
import { djangoFetch } from "@/lib/backend";
import { sessionToken,validRequestOrigin } from "@/lib/session";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { hasPreviewCapability, parseDeliveryPreview } from "@/lib/delivery-preview";

const reply=(data:unknown,status:number)=>NextResponse.json(data,{status,headers:{"Cache-Control":"private, no-store"}});
export async function POST(request:NextRequest,{params}:{params:Promise<{projectId:string}>}) {
  if(!validRequestOrigin(request))return reply({detail:"Invalid origin."},403);
  const {projectId}=await params;
  if(!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(projectId))return reply({detail:"Invalid project."},404);
  const token=await sessionToken();
  if(!token)return reply({detail:"Not authenticated."},401);
  let raw:string;
  try {
    raw=await readBoundedRequestBody(request,24576);
    const value=JSON.parse(raw);
    if(!value||typeof value!=="object"||Array.isArray(value)||Object.keys(value).sort().join(",")!=="event_type,field_map,payload,payload_format")return reply({detail:"Invalid preview request."},400);
  } catch(error){
    if(error instanceof RequestBodyError&&error.status===413)return reply({detail:"Preview too large."},413);
    if(error instanceof RequestBodyError&&error.status===408)return reply({detail:"Preview request timed out."},408);
    return reply({detail:"Invalid preview JSON."},400);
  }
  const result=await boundedBackendRead(signal=>djangoFetch("/control/v1/projects/"+projectId+"/delivery-preview/",{method:"POST",body:raw,signal},token),r=>r.json(),5000);
  const preview=parseDeliveryPreview(result?.data);
  if(!result?.ok||!preview)return reply({detail:"Preview unavailable or sample invalid."},result&&[400,401,403,404,413,429].includes(result.status)?result.status:503);
  return reply(preview,200);
}

export async function GET(_request:NextRequest,{params}:{params:Promise<{projectId:string}>}) {
  const {projectId}=await params;
  if(!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(projectId))return reply({available:false},404);
  const token=await sessionToken();
  if(!token)return reply({available:false},401);
  const result=await boundedBackendRead(
    signal=>djangoFetch("/control/v1/projects/"+projectId+"/delivery-preview/",{signal},token),
    r=>r.json(),4000,
  );
  if(!result?.ok||!hasPreviewCapability(result.data))
    return reply({available:false},result&&[401,403,404,429].includes(result.status)?result.status:503);
  return reply({available:true},200);
}
