import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import { SupportTicketManager } from "@/components/support-ticket-manager";

export const metadata: Metadata = { title: "Support inbox" };
export const dynamic = "force-dynamic";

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

export default async function SupportInboxPage() {
  const token = await sessionToken();
  if (!token) redirect("/login");
  let tickets: TicketSummary[] = [];
  let nextPage: number | null = null;
  let response: Response;
  try {
    response = await djangoFetch("/control/v1/support/admin/tickets/", {}, token);
  } catch {
    return <p role="alert">Support tickets are temporarily unavailable.</p>;
  }
  if (response.status === 401) redirect("/login");
  if (response.status === 403) return <p role="alert">Support administrator access is required.</p>;
  try {
    if (!response.ok) throw new Error("Support inbox unavailable.");
    const body = (await response.json()) as { tickets?: TicketSummary[]; next_page?: number | null };
    tickets = body.tickets ?? [];
    nextPage = body.next_page ?? null;
  } catch {
    return <p role="alert">Support tickets are temporarily unavailable.</p>;
  }
  return (
    <section className="support-inbox-page">
      <div className="section-line">
        <div>
          <span className="kicker">SUPPORT OPERATIONS</span>
          <h1>Support inbox</h1>
          <p>Review customer requests, add internal notes and respond when needed.</p>
        </div>
      </div>
      <SupportTicketManager tickets={tickets} initialNextPage={nextPage} />
    </section>
  );
}
