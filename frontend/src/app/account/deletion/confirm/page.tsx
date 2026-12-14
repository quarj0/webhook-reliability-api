import Link from "next/link";
import { AccountDeletion } from "@/components/account-deletion";

export const dynamic = "force-dynamic";
export const metadata = {
  title: "Confirm account deletion",
  referrer: "no-referrer",
  robots: { index: false, follow: false },
};

export default function ConfirmAccountDeletionPage() {
  return (
    <div className="auth-page">
      <main className="auth-card mx-auto my-16 w-full max-w-md">
        <Link href="/" className="auth-brand">Hookstride</Link>
        <section aria-label="Confirm account deletion">
          <h1>Confirm account deletion</h1>
          <p>Use the browser where you requested deletion. This action is permanent.</p>
          <AccountDeletion confirm />
        </section>
      </main>
    </div>
  );
}
