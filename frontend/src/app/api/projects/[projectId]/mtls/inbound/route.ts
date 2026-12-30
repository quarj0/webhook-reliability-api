import { relayInbound } from "@/lib/inbound-mtls-relay";
type Context={params:Promise<{projectId:string}>};
export async function GET(request:Request,context:Context){return relayInbound(request,(await context.params).projectId,"GET");}
export async function POST(request:Request,context:Context){return relayInbound(request,(await context.params).projectId,"POST");}
