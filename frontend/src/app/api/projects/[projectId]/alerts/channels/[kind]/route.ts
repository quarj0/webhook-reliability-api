import { type NextRequest } from "next/server";
import { forwardKind } from "@/lib/notification-channels-proxy";

type Context = { params: Promise<{ projectId: string; kind: string }> };

export function PUT(request: NextRequest, context: Context) { return forwardKind(request, context, "PUT"); }
export function PATCH(request: NextRequest, context: Context) { return forwardKind(request, context, "PATCH"); }
