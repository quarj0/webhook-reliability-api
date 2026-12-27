import {relayCliDevice} from "@/lib/cli-device-relay";
export async function POST(request:Request){return relayCliDevice(request,"inspect");}
