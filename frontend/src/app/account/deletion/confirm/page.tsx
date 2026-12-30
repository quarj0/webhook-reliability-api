import Link from "next/link";

export const metadata = {
  title: "Account deletion",
  referrer: "no-referrer",
  robots: { index: false, follow: false },
};

export default function RetiredEmailDeletionPage() {
  return (
    <div className="auth-page">
      <main className="auth-card mx-auto my-16 w-full max-w-md">
        <h1>Email-link deletion is no longer supported</h1>
        <p>Sign in and open Account settings to delete your account by typing your exact account email.</p>
        <Link href="/login">Sign in to Account settings</Link>
      </main>
    </div>
  );
}
