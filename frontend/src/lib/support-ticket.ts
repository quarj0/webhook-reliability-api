import { alertLink } from "./alert-link";
import { billingSignInDestination } from "./dashboard-billing-return";

const linkPrefix = "/support/tickets/";

export function ticketReference(
  input: string | null | undefined,
): string | null {
  const value = input?.trim().toUpperCase();
  return value && /^HS-[0-9A-F]{12}$/.test(value) ? value : null;
}

export function supportTicketDestination(
  input: string | null | undefined,
): string | null {
  if (!input?.startsWith(linkPrefix)) return null;
  const reference = ticketReference(input.slice(linkPrefix.length));
  return reference ? linkPrefix + reference : null;
}

export function authenticatedReturnDestination(input: string | null | undefined): string | null {
  if(input && alertLink(input)) return input;
  if(input==="/cli/authorize" || input==="/dashboard?mode=production&section=destinations" ||
     (input && /^\/dashboard\?mode=production&section=destinations&destination_project=[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(input)))return input;
  return supportTicketDestination(input) ?? billingSignInDestination(input);
}

export function signInDestination(input: string | null): string {
  return (
    authenticatedReturnDestination(input) ??
    (input &&
    /^\/app\/invitations\/accept\/\?token=[A-Za-z0-9_-]{20,128}$/.test(input)
      ? input
      : "/dashboard")
  );
}

export type TicketSummary = {
  id: string;
  reference: string;
  subject: string;
  category: string;
  priority: string;
  status: string;
  project: string | null;
  created_at: string;
};

export type TicketDetail = {
  reference: string;
  email: string;
  subject: string;
  description: string;
  category: string;
  priority: string;
  status: string;
  notes: { content: string; public: boolean; customer?: boolean; created_at: string }[];
  conversation: { role: string; content: string }[];
};

export function ticketsMatchingReference<T extends { reference: string }>(
  tickets: T[],
  reference: string | null,
): T[] {
  // Around a rolling deployment, an older API can ignore the reference filter.
  return reference
    ? tickets.filter((ticket) => ticket.reference === reference)
    : tickets;
}
