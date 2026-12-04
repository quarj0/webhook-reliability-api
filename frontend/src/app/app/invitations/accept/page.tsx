import Link from "next/link";
import { redirect } from "next/navigation";

import { AcceptInvitation } from "@/components/accept-invitation";
import { workspaceInvitationSignInUrl } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export const metadata = {
  title: "Accept invitation",
  robots: { index: false, follow: false },
};

export default async function InvitationPage({
  searchParams,
}: {
  searchParams: Promise<{ token?: string }>;
}) {
  const { token = "" } = await searchParams;
  if (!/^[A-Za-z0-9_-]{20,128}$/.test(token)) {
    return (
      <main className="wrap py-24">
        <p className="error">Invalid invitation link.</p>
        <Link href="/login" className="btn secondary mt-6">
          Sign in
        </Link>
      </main>
    );
  }
  const signInUrl = workspaceInvitationSignInUrl(token);
  const session = await sessionToken();
  if (!session) redirect(signInUrl);
  return (
    <main className="wrap py-20">
      <div className="panel mx-auto max-w-lg p-9">
        <h1 className="text-3xl font-bold">Join this Hookstride workspace</h1>
        <p className="muted mt-3">
          The invitation is bound to the email address that received it. Accept
          to add this workspace to your account.
        </p>
        <AcceptInvitation token={token} signInUrl={signInUrl} />
      </div>
    </main>
  );
}
