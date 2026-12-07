import type { Metadata } from "next";
import Link from "next/link";
import { GuestSupportTicket } from "@/components/guest-support-ticket";

export const metadata: Metadata = {
  title: "Your support conversation",
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

export default async function SupportTicketPage({ searchParams }: {
  searchParams: Promise<{ guest_ticket?: string | string[] }>;
}) {
  const ticket = (await searchParams).guest_ticket;
  const validTicket = typeof ticket === "string" &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(ticket);
  return (
    <main className="mx-auto max-w-2xl space-y-4 px-4 py-8 sm:px-6">
      <Link className="underline" href="/support">Back to support</Link>
      <h1 className="text-2xl font-semibold">Your support conversation</h1>
      {validTicket ? <GuestSupportTicket key={ticket} ticket={ticket} />
        : <p>Open the link from your support request to view your conversation.</p>}
    </main>
  );
}
