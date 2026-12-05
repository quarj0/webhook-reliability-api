import { type NextRequest } from "next/server";
import { forwardChannel } from "@/lib/notification-channels-proxy";

export async function GET(request: NextRequest, { params }: { params: Promise<{ projectId: string }> }) {
  return forwardChannel(request, (await params).projectId, "GET");
}
