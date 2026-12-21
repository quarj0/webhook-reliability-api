import { relayInbound } from "@/lib/inbound-mtls-relay";
type Context={params:Promise<{projectId:string;credentialId:string}>};
export async function DELETE(request:Request,context:Context){const {projectId,credentialId}=await context.params;return relayInbound(request,projectId,"DELETE",credentialId);}
