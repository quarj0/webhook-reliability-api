import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import { SupportTicketManager } from "@/components/support-ticket-manager";
import {
  ticketReference,
  ticketsMatchingReference,
  type TicketDetail,
  type TicketSummary,
} from "@/lib/support-ticket";

export const metadata: Metadata = { title: "Support inbox" };
export const dynamic = "force-dynamic";

export default async function SupportInboxPage({
  searchParams,
}: {
  searchParams: Promise<{ reference?: string | string[] }>;
}) {
  const { reference: query } = await searchParams;
  const reference = typeof query === "string" ? ticketReference(query) : null;
  const invalidReference = query !== undefined && !reference;
  const token = await sessionToken();
  if (!token) redirect("/login");
  let tickets: TicketSummary[] = [];
  let nextPage: number | null = null;
  let detail: TicketDetail | null = null;
  let response: Response;
  try {
    response = await djangoFetch(
      "/control/v1/support/admin/tickets/" +
        (reference ? "?" + new URLSearchParams({ reference }) : ""),
      {},
      token,
    );
  } catch {
    return <p role="alert">Support tickets are temporarily unavailable.</p>;
  }
  if (response.status === 401) redirect("/login");
  if (response.status === 403)
    return <p role="alert">Support administrator access is required.</p>;
  try {
    if (!response.ok) throw new Error("Support inbox unavailable.");
    const body = (await response.json()) as {
      tickets?: TicketSummary[];
      next_page?: number | null;
    };
    if (!invalidReference) {
      tickets = ticketsMatchingReference(body.tickets ?? [], reference);
      nextPage = body.next_page ?? null;
    }
    if (reference && tickets.length === 1 && nextPage === null) {
      const selected = await djangoFetch(
        "/control/v1/support/admin/tickets/" + tickets[0].id + "/",
        {},
        token,
      );
      if (selected.ok) {
        const result = (await selected.json()) as TicketDetail;
        if (result.reference === reference) detail = result;
      }
    }
  } catch {
    return <p role="alert">Support tickets are temporarily unavailable.</p>;
  }
  return (
    <section className="support-inbox-page">
      <div className="section-line">
        <div>
          <span className="kicker">SUPPORT OPERATIONS</span>
          <h1>Support inbox</h1>
          <p>
            Review customer requests, add internal notes and respond when
            needed.
          </p>
        </div>
      </div>
      <SupportTicketManager
        key={reference ?? (invalidReference ? "invalid" : "inbox")}
        tickets={tickets}
        initialNextPage={nextPage}
        reference={reference}
        invalidReference={invalidReference}
        initialDetail={detail}
      />
    </section>
  );
}
