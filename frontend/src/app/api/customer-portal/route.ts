import {djangoFetch,readResponse} from "@/lib/backend";

// This endpoint never reads or forwards dashboard cookies. The scoped
// delegation is the only credential, including when embedded by a merchant.
const headers={"Cache-Control":"private, no-store","Access-Control-Allow-Origin":"*"};
const reply=(data:unknown,status:number)=>Response.json(data,{status,headers});
export function OPTIONS(){
  return new Response(null,{status:204,headers:{...headers,"Access-Control-Allow-Methods":"POST",
    "Access-Control-Allow-Headers":"Content-Type, X-Portal-Session"}});
}
// Bound bytes while reading; endpoint creation can include up to 100 route UUIDs.
async function boundedBody(request:Request):Promise<string|null>{
  const reader=request.body?.getReader();
  if(!reader)return "";
  const decoder=new TextDecoder();
  let size=0,body="";
  try{
    while(true){
      const chunk=await reader.read();
      if(chunk.done)break;
      size+=chunk.value.byteLength;
      if(size>8192){await reader.cancel();return null;}
      body+=decoder.decode(chunk.value,{stream:true});
    }
    return body+decoder.decode();
  }finally{reader.releaseLock();}
}
export async function POST(request:Request){
  const token=request.headers.get("X-Portal-Session")??"";
  if(!/^[\w-]{43}$/.test(token))return reply({},404);
  if(!request.headers.get("content-type")?.startsWith("application/json"))return reply({},415);
  const length=request.headers.get("content-length");
  if(length!==null&&(!/^\d+$/.test(length)||Number(length)>8192))return reply({},413);
  try{
    const body=await boundedBody(request);
    if(body===null)return reply({},413);
    const response=await djangoFetch("/control/v2/customer-portal/",{method:"POST",body,
      headers:{"X-Portal-Session":token},signal:AbortSignal.timeout(12000)});
    const data=await readResponse(response);
    if(!response.ok)return reply({detail:response.status===400&&Array.isArray(data)?data[0]:undefined},response.status);
    return reply(data,200);
  }catch{return reply({},503);}
}
