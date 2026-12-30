import {djangoFetch, readResponse} from "@/lib/backend";
import {sessionToken, validRequestOrigin} from "@/lib/session";

const reply=(body:unknown,status:number)=>Response.json(body,{status,headers:{"Cache-Control":"private, no-store"}});

async function relay(request:Request,{params}:{params:Promise<{projectId:string}>}){
  const {projectId}=await params;
  if(!/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(projectId))return reply({},404);
  const token=await sessionToken();
  if(!token)return reply({},401);
  const method=request.method;
  let body;
  if(method!=="GET"){
    if(!validRequestOrigin(request))return reply({},403);
    if(!request.headers.get("content-type")?.startsWith("application/json"))return reply({},415);
    body=await request.text();
    if(body.length>96000)return reply({},413);
  }
  try{
    const result=await djangoFetch("/control/v2/projects/"+projectId+"/portal-sessions/",
      {method,body,signal:AbortSignal.timeout(9000)},token);
    const data=await readResponse(result);
    if(!result.ok){
      const error=data as Record<string,unknown>|null;
      const message=error&&typeof error==="object"?Object.values(error).flat().find(v=>typeof v==="string"):null;
      return reply({detail:result.status<500&&message?message:"Portal settings unavailable."},result.status);
    }
    return reply(data,result.status);
  }catch{return reply({detail:"Could not confirm portal settings. Refresh and try again."},503);}
}
export {relay as GET, relay as POST, relay as PUT};
