import { NextRequest, NextResponse } from "next/server";
import { djangoFetch } from "@/lib/backend";
import { SESSION_COOKIE, unsealSessionToken, validRequestOrigin } from "@/lib/session";

const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const revisionPattern = /^[0-9a-f]{64}$/;
const INTERVAL_MS = 5_000;
const STREAM_MS = 25_000;
const headers = { "Cache-Control": "private, no-store" };
const failure = (status: number) => NextResponse.json({detail:"Delivery stream unavailable."}, {status, headers});

// Browser receives only fixed event names and fixed JSON; the private opaque
// revision is used for comparison here, never streamed to the browser.
async function revision(project: string, token: string, signal: AbortSignal) {
  try {
    const result = await djangoFetch(`/control/v2/projects/${project}/events/revision/`, {signal:AbortSignal.any([signal,AbortSignal.timeout(4_000)])}, token);
    const status = result.status;
    if (status !== 200) return {status:[401,403,404,409,429].includes(status)?status:503, value:null};
    const raw = await result.json().catch(()=>null);
    if (!raw || typeof raw !== "object" || Object.keys(raw).length!==2 || raw.project!==project || typeof raw.revision!=="string" || !revisionPattern.test(raw.revision)) return {status:503,value:null};
    return {status:200,value:raw.revision as string};
  } catch { return {status:503,value:null}; }
}

export async function GET(request: NextRequest) {
  const params=request.nextUrl.searchParams;
  const project=params.get("project");
  if(!project || !uuid.test(project) || params.size!==1 || params.getAll("project").length!==1) return failure(400);
  const site=request.headers.get("sec-fetch-site");
  if ((site && site!=="same-origin" && site!=="none") || (request.headers.has("origin") && !validRequestOrigin(request))) return failure(403);
  const sealed=request.cookies.get(SESSION_COOKIE)?.value;
  const token=sealed?unsealSessionToken(sealed):null;
  if(!sealed || !token) return failure(401);
  const stop=new AbortController();
  let timer:ReturnType<typeof setTimeout>|undefined;
  let resolveSleep:(()=>void)|undefined;
  const aborted=()=>{stop.abort();if(timer)clearTimeout(timer);resolveSleep?.();};
  request.signal.addEventListener("abort",aborted,{once:true});
  if(request.signal.aborted) stop.abort();
  const first=await revision(project,token,stop.signal);
  if(first.status!==200 || !first.value || stop.signal.aborted){ request.signal.removeEventListener("abort",aborted); return failure(first.status===200?503:first.status); }
  const encoder=new TextEncoder();
  const cleanup=()=>{aborted();request.signal.removeEventListener("abort",aborted);};
  const stream=new ReadableStream<Uint8Array>({
    start(controller){
      void (async()=>{
      let last=first.value;
      const end=Date.now()+STREAM_MS;
      const frame=(name:string)=>{ if(!stop.signal.aborted) controller.enqueue(encoder.encode(`event: ${name}\ndata: {}\n\n`)); };
      try {
        frame("ready"); // Full authoritative catch-up on every connection.
        while(!stop.signal.aborted && Date.now()<end){
          await new Promise<void>(resolve=>{resolveSleep=resolve;timer=setTimeout(resolve,Math.min(INTERVAL_MS,Math.max(0,end-Date.now())));});
          timer=undefined;resolveSleep=undefined;
          if(stop.signal.aborted || Date.now()>=end) break;
          if(unsealSessionToken(sealed)!==token){frame("denied");break;}
          const next=await revision(project,token,stop.signal);
          if(stop.signal.aborted) break;
          if(next.status!==200 || !next.value){frame([401,403,404,409].includes(next.status)?"denied":"unavailable");break;}
          if(next.value!==last){last=next.value;frame("invalidate");}
          else controller.enqueue(encoder.encode(": heartbeat\n\n"));
        }
        if(!stop.signal.aborted && Date.now()>=end)frame("rotate");
        if(!stop.signal.aborted) controller.close();
      } catch {if(!stop.signal.aborted){try{frame("unavailable");controller.close();}catch{/* Client disconnected. */}}}
      finally {try{controller.close();}catch{/* Already closed or cancelled. */}cleanup();}
      })();
    },
    cancel(){cleanup();},
  });
  return new Response(stream,{headers:{...headers,"Content-Type":"text/event-stream; charset=utf-8","X-Accel-Buffering":"no","X-Content-Type-Options":"nosniff"}});
}
