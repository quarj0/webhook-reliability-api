import Image from "next/image";
import Link from "next/link";
import type { ReactNode } from "react";
import { redirect } from "next/navigation";
import { MailCheck, MailWarning } from "lucide-react";

import { AcceptInvitation } from "@/components/accept-invitation";
import { sessionToken } from "@/lib/session";
import "./invitation.css";

export const metadata = {
  title: "Accept invitation",
  robots: { index: false, follow: false },
};

function InvitationFrame({
  invalid = false,
  children,
}: {
  invalid?: boolean;
  children: ReactNode;
}) {
  return (
    <main className="hs-invite-page">
      <section className="hs-invite-card" aria-labelledby="invite-title">
        <div className="hs-invite-brand">
          <Image src="/mark.svg" width={30} height={30} alt="" />
          Hookstride<span className="text-[#ff8b65]">.</span>
        </div>
        <div className="hs-invite-body">
          <div className="hs-invite-icon" aria-hidden="true">
            {invalid ? <MailWarning size={23} /> : <MailCheck size={23} />}
          </div>
          <p className="hs-invite-kicker">Workspace invitation</p>
          <h1 id="invite-title">
            {invalid ? "This link isn’t valid" : "Join your workspace"}
          </h1>
          {children}
        </div>
      </section>
    </main>
  );
}

export default async function InvitationPage({
  searchParams,
}: {
  searchParams: Promise<{ token?: string }>;
}) {
  const { token = "" } = await searchParams;
  if (!/^[A-Za-z0-9_-]{20,128}$/.test(token)) {
    return (
      <InvitationFrame invalid>
        <p className="hs-invite-copy">
          Open the original invitation email and try its link again. If it still
          doesn’t work, ask the workspace administrator for a new invite.
        </p>
        <div className="hs-invite-links">
          <Link href="/login">Sign in to Hookstride</Link>
        </div>
      </InvitationFrame>
    );
  }
  const session = await sessionToken();
  if (!session)
    redirect(
      "/login?next=" +
        encodeURIComponent("/app/invitations/accept/?token=" + token),
    );
  return (
    <InvitationFrame>
      <p className="hs-invite-copy">
        Accept the invitation using the same email address it was sent to.
      </p>
      <AcceptInvitation token={token} />
    </InvitationFrame>
  );
}
