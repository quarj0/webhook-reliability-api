import Link from "next/link";
import { redirect } from "next/navigation";

import { DashboardUnavailableAccountControls, DashboardUnavailableSecurityControls } from "@/components/dashboard-reference-states";
import AuthenticatorPanel from "@/components/security-panel";
import ControlTokenPanel from "@/components/control-token-panel";
import { TypedAccountDeletion } from "@/components/typed-account-deletion";
import { djangoFetch } from "@/lib/backend";
import { dashboardProfile } from "@/lib/dashboard-data";
import { sessionToken } from "@/lib/session";

export const metadata = { title: "Account settings" };

export default async function AccountSettingsPage({ searchParams }: { searchParams: Promise<{ tab?: string; project?: string }> }) {
  const { tab, project } = await searchParams;
  const active = tab === "security" || tab === "tokens" ? tab : "general";
  const tabs = [{id:"general",label:"General"}, {id:"security",label:"Security"}, {id:"tokens",label:"Control tokens"}];
  const token = await sessionToken();
  if (!token) redirect("/login");
  const [profile, response] = await Promise.all([
    dashboardProfile(token).catch(() => null),
    djangoFetch("/control/v2/account/deletion/", {}, token).catch(() => null),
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
      <nav className="workspace-actions" aria-label="Account settings tabs">
        {tabs.map(item => <Link key={item.id} aria-current={active === item.id ? "page" : undefined} className="workspace-button workspace-button-alt" href={"/dashboard/account?tab=" + item.id + (project ? "&project=" + encodeURIComponent(project) : "")}>{item.label}</Link>)}
      </nav>
      {active === "security" ? <><AuthenticatorPanel /><DashboardUnavailableSecurityControls /></> : active === "tokens" ? <ControlTokenPanel /> : <>
      <section className="workspace-card" aria-labelledby="account-profile">
        <h2 id="account-profile">Profile and access</h2>
        {profile?.data?.email && (
          <p>
            Signed in as <strong>{profile.data.email}</strong>
          </p>
        )}

      </section>
      <DashboardUnavailableAccountControls />
      <section className="workspace-card" aria-labelledby="delete-account">
        <h2 id="delete-account">Delete account</h2>
        {scope ? (
          <>
            <p>
              Deletion removes your account and personal workspaces permanently.
              Billing records required for retention are stored separately and
              expire on schedule.
            </p>
            {scope.workspaces.length > 0 && (
              <ul>
                {scope.workspaces.map((name, index) => (
                  <li key={name + index}>{name}</li>
                ))}
              </ul>
            )}
            <TypedAccountDeletion email={scope.email} />
          </>
        ) : (
          <p>
            {issue ??
              "Self-service account deletion is unavailable. Contact Hookstride Support."}
          </p>
        )}
      </section>
      </>}
    </div>
  );
}
