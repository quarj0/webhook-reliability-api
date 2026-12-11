import Link from "next/link";
import { redirect } from "next/navigation";

import { AccountDeletion } from "@/components/account-deletion";
import { djangoFetch } from "@/lib/backend";
import { dashboardProfile } from "@/lib/dashboard-data";
import { sessionToken } from "@/lib/session";

export const metadata = { title: "Account settings" };

export default async function AccountSettingsPage() {
  const token = await sessionToken();
  if (!token) redirect("/login");
  const [profile, response] = await Promise.all([
    dashboardProfile(token).catch(() => null),
    djangoFetch("/control/v1/account/deletion/", {}, token).catch(() => null),
  ]);
  const scope = response?.ok
    ? ((await response.json()) as { email: string; workspaces: string[] })
    : null;
  const issue =
    response?.status === 400
      ? ((await response.json()) as { detail?: string }).detail
      : null;

  return (
    <div className="workspace-main">
      <header className="workspace-heading">
        <h1>Account settings</h1>
      </header>
      <section className="workspace-card" aria-labelledby="account-profile">
        <h2 id="account-profile">Profile and access</h2>
        {profile?.data?.email && (
          <p>
            Signed in as <strong>{profile.data.email}</strong>
          </p>
        )}
        <div className="workspace-actions">
          <Link
            className="workspace-button workspace-button-alt"
            href="/dashboard/security"
          >
            Authenticator
          </Link>
          <Link
            className="workspace-button workspace-button-alt"
            href="/dashboard/control-token"
          >
            Control tokens
          </Link>
        </div>
      </section>
      <section className="workspace-card" aria-labelledby="delete-account">
        <h2 id="delete-account">Delete account</h2>
        {scope ? (
          <>
            <p>
              Deletion removes your account and personal workspaces permanently.
              Billing records required for retention are stored separately and
              expire on schedule.
            </p>
            <p>A confirmation link will be sent to {scope.email}.</p>
            {scope.workspaces.length > 0 && (
              <ul>
                {scope.workspaces.map((name, index) => (
                  <li key={name + index}>{name}</li>
                ))}
              </ul>
            )}
            <AccountDeletion email={scope.email} />
          </>
        ) : (
          <p>
            {issue ??
              "Self-service account deletion is unavailable. Contact Hookstride Support."}
          </p>
        )}
      </section>
    </div>
  );
}
