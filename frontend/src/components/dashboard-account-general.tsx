import { Mail, ShieldAlert, ShieldCheck } from "lucide-react";
import type { ReactNode } from "react";

const unavailable = <span className="workspace-badge">Unavailable</span>;

export function DashboardAccountGeneral({ email, deletion, deleteUnavailable, profileControls, emailControls }: {
  email?: string;
  deletion?: ReactNode;
  deleteUnavailable?: string;
  profileControls?: ReactNode;
  emailControls?: ReactNode;
}) {
  return <div className="workspace-panels">
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      <section className="workspace-card" aria-labelledby="personal-profile-heading">
        <div className="workspace-card-head">
          <div>
            <h2 id="personal-profile-heading">Personal Profile</h2>
            <p>Manage your personal identity and sign-in credentials.</p>
          </div>
          {!profileControls && unavailable}
        </div>
        {profileControls ?? <>
        <fieldset disabled className="flex min-w-0 flex-wrap items-end gap-2">
          <label className="workspace-field min-w-0 flex-1"><span>Full name</span><input autoComplete="name" /></label>
          <button type="button" className="workspace-button">Save</button>
        </fieldset>
        <p className="workspace-muted">Profile editing isn't available in the dashboard yet.</p>
        </>}
      </section>
      <section className="workspace-card" aria-labelledby="primary-email-heading">
        <div className="workspace-card-head">
          <div>
            <h2 id="primary-email-heading" className="flex items-center gap-2"><Mail size={16} aria-hidden="true" /> Primary Email Address</h2>
            <p>Used for sign-in, billing receipts, and security alerts.</p>
          </div>
          {!emailControls && unavailable}
        </div>
        <dl className="workspace-empty min-w-0 break-all">
          <dt>Current email</dt>
          <dd>{email ?? "Email could not be loaded."}</dd>
        </dl>
        {emailControls ?? <>
        <fieldset disabled className="flex min-w-0 flex-wrap items-end gap-2">
          <label className="workspace-field min-w-0 flex-1"><span>New email address</span><input type="email" autoComplete="email" /></label>
          <button type="button" className="workspace-button">Send Verification</button>
        </fieldset>
        <p className="workspace-muted">Changing your primary email address isn't available in the dashboard yet.</p>
        </>}
      </section>
    </div>
    <section className="workspace-card" aria-labelledby="active-sessions-heading">
      <div className="workspace-card-head">
        <div>
          <h2 id="active-sessions-heading" className="flex items-center gap-2"><ShieldCheck size={16} aria-hidden="true" /> Active Login Sessions</h2>
          <p>Devices and CLI sessions authenticated with your account.</p>
        </div>
        {unavailable}
      </div>
      <p className="workspace-muted">Listing or revoking all account sessions isn't available in the dashboard yet.</p>
      <button type="button" className="workspace-button workspace-button-alt" disabled>Revoke Session</button>
    </section>
    <section className="workspace-card workspace-danger" aria-labelledby="delete-account">
      <div className="workspace-card-head">
        <h2 id="delete-account" className="flex items-center gap-2"><ShieldAlert size={16} aria-hidden="true" /> Danger Zone: Delete Personal Account</h2>
        {!deletion && unavailable}
      </div>
      {deletion ?? <>
        <p className="workspace-muted">{deleteUnavailable}</p>
        <button type="button" className="workspace-button workspace-button-danger" disabled>Delete Account</button>
      </>}
    </section>
  </div>;
}
