import Link from "next/link";

export const metadata = {
  title: "Account deletion",
  referrer: "no-referrer",
  robots: { index: false, follow: false },
};

export default function AccountDeletionCompletePage() {
  return (
    <div className="auth-page">
      <main className="auth-card mx-auto my-16 w-full max-w-md">
        <h1>Account deletion requested</h1>
        <p role="status">Account deletion is queued and access has been revoked.</p>
        <Link href="/">Return to Hookstride</Link>
      </main>
    </div>
  );
}
