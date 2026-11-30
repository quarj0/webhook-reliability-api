import { readBoundedRequestBody, RequestBodyError } from "@/lib/bounded-request-body";
import { NextRequest, NextResponse } from "next/server";
import { djangoFetch } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { parseChannelInput, parseChannelState, type ChannelInput } from "@/lib/notification-channel";

const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const reply = (body: unknown, status: number) => NextResponse.json(body, {status, headers:{"Cache-Control":"private, no-store"}});
type Context = {params: Promise<{projectId:string}>};
async function forward(request: NextRequest, context: Context, write: boolean) {
  if (write && !validRequestOrigin(request)) return reply({detail:"Invalid origin."},403);
  const {projectId} = await context.params;
  if (!uuid.test(projectId)) return reply({detail:"Invalid project."},404);
  const token = await sessionToken();
  if (!token) return reply({detail:"Not authenticated."},401);
  let input: ChannelInput | null = null;
  if (write) {
    try {
      const raw = await readBoundedRequestBody(request,4096);
      input = parseChannelInput(JSON.parse(raw));
    } catch (error) {
      if (error instanceof RequestBodyError && error.status === 413) return reply({detail:"Request too large."},400);
      if (error instanceof RequestBodyError && error.status === 408) return reply({detail:"Channel request timed out."},408);
      return reply({detail:"Invalid channel configuration."},400);
    }
    if (!input) return reply({detail:"Invalid channel configuration."},400);
  }
  const result = await boundedBackendRead(
    signal => djangoFetch("/control/v1/projects/" + projectId + "/alerts/channel/", {
      method: write ? "PUT" : "GET", signal, ...(input ? {body:JSON.stringify(input)} : {}),
    }, token), r => r.json(), write ? 10000 : 4000,
  );
  const snapshot = parseChannelState(result?.data);
  if (!result?.ok || !snapshot || (input && (snapshot.selected !== input.kind || !snapshot.active)))
    return reply({detail:"Channel configuration could not be confirmed."},
      result && [400,401,403,404,429].includes(result.status) ? result.status : 503);
  return reply(snapshot,200);
}
export async function GET(request: NextRequest, context: Context) { return forward(request,context,false); }
export async function PUT(request: NextRequest, context: Context) { return forward(request,context,true); }
