import { AccountDeletion } from "@/components/account-deletion";

export const metadata = {
  title: "Confirm account deletion",
  referrer: "no-referrer",
};

export default function ConfirmAccountDeletionPage() {
  return (
    <div className="workspace-main">
      <header className="workspace-heading">
        <h1>Confirm account deletion</h1>
      </header>
      <section className="workspace-card" aria-label="Confirm account deletion">
        <p>
          Deletion permanently removes your account and the personal workspaces
          listed when you requested the link. Use the same signed-in browser.
        </p>
        <AccountDeletion confirm />
      </section>
    </div>
  );
}
