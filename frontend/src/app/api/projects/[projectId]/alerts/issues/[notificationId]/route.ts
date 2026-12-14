import { NextRequest, NextResponse } from "next/server";

import { parseAlertIssue, parseIssueAction, alertIssueId, issueActionConfirmed, type IssueAction } from "@/lib/alert-issue";
import { djangoFetch } from "@/lib/backend";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { sessionToken, validRequestOrigin } from "@/lib/session";

type Context = { params: Promise<{ projectId: string; notificationId: string }> };

const reply = (data: unknown, status: number) => NextResponse.json(data, {
  status, headers: { "Cache-Control": "private, no-store" },
});

async function forward(request: NextRequest, context: Context, write: boolean) {
  if (write && !validRequestOrigin(request)) return reply({ detail: "Invalid origin." }, 403);
  const { projectId, notificationId } = await context.params;
  const project = alertIssueId(projectId);
  const issue = alertIssueId(notificationId);
  if (!project || !issue) return reply({ detail: "Alert issue not found." }, 404);
  const token = await sessionToken();
  if (!token) return reply({ detail: "Not authenticated." }, 401);
  let action: IssueAction | null = null;
  if (write) {
    try { action = parseIssueAction(await request.json()); } catch { /* Malformed JSON. */ }
    if (!action) return reply({ detail: "Choose a valid alert action." }, 400);
  }
  const result = await boundedBackendRead(
    signal => djangoFetch("/control/v1/projects/" + project + "/alerts/issues/" + issue + "/", {
      method: write ? "PATCH" : "GET", signal, ...(action ? { body: JSON.stringify({ action }) } : {}),
    }, token), response => response.json(), 5000,
  );
  const snapshot = parseAlertIssue(result?.data, issue);
  if (!result?.ok || !snapshot || (action && !issueActionConfirmed(snapshot, action))) {
    const status = result && [400, 401, 403, 404, 429].includes(result.status) ? result.status : 503;
    return reply({ detail: "Alert issue could not be confirmed." }, status);
  }
  return reply(snapshot, 200);
}

export function GET(request: NextRequest, context: Context) {
  return forward(request, context, false);
}

export function PATCH(request: NextRequest, context: Context) {
  return forward(request, context, true);
}
