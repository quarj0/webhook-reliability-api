import type { HandoffTopic } from "./support-handoff";
import { isPublicAccountId } from "./account-profile";

// This header only narrows an existing support request. Account identity and
// access still come exclusively from the verified server session.
export const accountSupportHeader = "x-hookstride-support-context";
export const accountSupportValue = "account";

export function isAccountSupport(headers: Headers) {
  return headers.get(accountSupportHeader) === accountSupportValue;
}

export function accountSupportDenied(status: 401 | 403) {
  return Response.json({ detail: status === 401
    ? "Sign in again to use account support."
    : "Account support does not include project context." }, {
    status, headers: { "Cache-Control": "private, no-store" },
  });
}

type AccountHandoff = { id: string; conversation?: string; ticketId?: string; topic?: HandoffTopic };
const supportUuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const accountHandoffKey = (accountId: string) => "hookstride:support:pending-account-handoff:v2:" + accountId.toLowerCase();

export function readAccountHandoff(accountId: string): AccountHandoff | null {
  if (!isPublicAccountId(accountId)) return null;
  try {
    const value = JSON.parse(sessionStorage.getItem(accountHandoffKey(accountId)) ?? "null") as AccountHandoff | null;
    if (!value || typeof value.id !== "string" || !supportUuid.test(value.id) ||
        (value.conversation !== undefined && (typeof value.conversation !== "string" || !value.conversation || value.conversation.length > 500))) return null;
    if (value.topic !== undefined && !["billing", "account", "integration", "other"].includes(value.topic)) return null;
    return { id: value.id, ...(value.topic ? { topic: value.topic } : {}), ...(value.conversation ? { conversation: value.conversation } : {}),
      ...(typeof value.ticketId === "string" && supportUuid.test(value.ticketId) ? { ticketId: value.ticketId } : {}),
    };
  } catch { return null; }
}

export function rememberAccountHandoff(accountId: string, value: AccountHandoff) {
  if (!isPublicAccountId(accountId)) return false;
  try {
    sessionStorage.setItem(accountHandoffKey(accountId), JSON.stringify(value));
    const saved = readAccountHandoff(accountId);
    return saved?.id === value.id && saved.conversation === value.conversation && saved.ticketId === value.ticketId && saved.topic === value.topic;
  } catch { return false; }
}

export function clearAccountHandoff(accountId: string, id: string) {
  if (!isPublicAccountId(accountId)) return;
  try {
    if (readAccountHandoff(accountId)?.id === id) sessionStorage.removeItem(accountHandoffKey(accountId));
  } catch { /* Keep an unconfirmed request bound rather than making a second one. */ }
}
