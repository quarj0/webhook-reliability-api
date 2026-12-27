import { NextRequest, NextResponse } from "next/server";
import { djangoFetch } from "@/lib/backend";
import { managementPageNumber,parseManagementPage } from "@/lib/management-tokens";
import { sessionToken } from "@/lib/session";

const reply=(body:unknown,status:number)=>NextResponse.json(body,{status,headers:{"Cache-Control":"private, no-store"}});
// Read-only, current-user-scoped proxy. Only allowlisted masked summaries.
export async function GET(request: NextRequest) {
  const token = await sessionToken();
  if (!token) return reply({detail:"Not authenticated."},401);
  const page=managementPageNumber(request.nextUrl.searchParams.get("page"),1,10000);
  const size=managementPageNumber(request.nextUrl.searchParams.get("page_size"),50,100);
  if(page===null||size===null)return reply({detail:"Invalid pagination."},400);
  try {
    const response=await djangoFetch(
      "/control/v2/security/management-tokens/?"+new URLSearchParams({page:String(page),page_size:String(size)}),
      {signal:AbortSignal.timeout(5000)},token,
    );
    if(!response.ok){
      if(response.status===401)return reply({detail:"Sign in again."},401);
      if(response.status===403)return reply({detail:"Complete MFA before managing tokens."},403);
      if(response.status===429)return reply({detail:"Too many requests. Try again shortly."},429);
      return reply({detail:"Token history unavailable."},503);
    }
    const parsed=parseManagementPage(await response.json(),page,size);
    return parsed?reply(parsed,200):reply({detail:"Token history unavailable."},503);
  } catch { return reply({detail:"Token history unavailable."},503); }
}
