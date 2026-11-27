import { redirect } from "next/navigation";

import { AccountDeletion } from "@/components/account-deletion";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export const metadata = { title: "Account settings" };

export default async function AccountSettingsPage() {
  const token = await sessionToken();
  if (!token) redirect("/login");
  const response = await djangoFetch("/control/v1/account/deletion/", {}, token).catch(() => null);
  const scope = response?.ok ? await response.json() as { email: string; workspaces: string[] } : null;
  const issue = response?.status === 400
    ? (await response.json() as { detail?: string }).detail : null;

  return <div className="workspace-main">
    <header className="workspace-heading"><h1>Account settings</h1></header>
    <section className="workspace-card" aria-labelledby="delete-account">
      <h2 id="delete-account">Delete account</h2>
      {scope ? <>
        <p>Deletion removes your account and personal workspaces permanently. Billing records required
          for retention are stored separately and expire on schedule.</p>
        <p>A confirmation link will be sent to {scope.email}.</p>
        {scope.workspaces.length > 0 && <ul>{scope.workspaces.map((name, index) =>
          <li key={name + index}>{name}</li>)}</ul>}
        <AccountDeletion/>
      </> : <p>{issue ?? "Self-service account deletion is unavailable. Contact Hookstride Support."}</p>}
    </section>
  </div>;
}
