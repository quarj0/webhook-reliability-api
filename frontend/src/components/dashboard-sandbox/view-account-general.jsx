import { useState } from "react";
import { DashboardAccountGeneral } from "../dashboard-account-general";
import { SettingsDialog } from "../settings-dialog";

const defaultProfile = { name: "Demo Account", email: "demo@example.test", deleted: false };
const mockCode = "00000000";

export function SandboxAccountGeneral({ profile = defaultProfile, updateProfile, triggerToast }) {
  const [name, setName] = useState(null);
  const [newEmail, setNewEmail] = useState("");
  const [pendingEmail, setPendingEmail] = useState("");
  const [code, setCode] = useState("");
  const [confirm, setConfirm] = useState(null);
  const change = (patch) => updateProfile((current = defaultProfile) => ({ ...current, ...patch }));
  const displayName = name ?? profile.name;
  const accountDisabled = profile.deleted || !updateProfile;
  return <DashboardAccountGeneral email={profile.email}
    profileControls={<form onSubmit={(event) => {
      event.preventDefault();
      if (accountDisabled || !displayName.trim()) return;
      change({ name: displayName.trim() });
      setName(null);
      triggerToast("Test profile saved", "Your signed-in account was not changed.");
    }}>
      <fieldset disabled={accountDisabled} className="flex min-w-0 flex-wrap items-end gap-2">
        <label className="workspace-field min-w-0 flex-1">Full name<input value={displayName} required maxLength={120} onChange={event => setName(event.target.value)} /></label>
        <button type="submit" className="workspace-button">Save</button>
      </fieldset>
      <p className="workspace-muted">Changes apply only to the simulated account in this browser.</p>
    </form>}
    emailControls={pendingEmail && !accountDisabled ? <form onSubmit={(event) => {
      event.preventDefault();
      if (code !== mockCode) return;
      change({ email: pendingEmail });
      setPendingEmail("");
      setNewEmail("");
      setCode("");
      triggerToast("Test email changed", "No email was sent and your sign-in was not changed.");
    }}>
      <p className="workspace-muted break-all">Confirm change to {pendingEmail} with Test code <code>{mockCode}</code>. No email was sent.</p>
      <label className="workspace-field">Test verification code<input value={code} inputMode="numeric" maxLength={8} onChange={event => setCode(event.target.value)} /></label>
      <div className="workspace-actions">
        <button type="submit" className="workspace-button" disabled={code !== mockCode}>Verify &amp; Switch</button>
        <button type="button" className="workspace-button workspace-button-alt" onClick={() => { setPendingEmail(""); setCode(""); }}>Cancel</button>
      </div>
    </form> : <form onSubmit={(event) => {
      event.preventDefault();
      if (!accountDisabled && newEmail.trim() && newEmail.trim() !== profile.email) setPendingEmail(newEmail.trim());
    }}>
      <fieldset disabled={accountDisabled} className="flex min-w-0 flex-wrap items-end gap-2">
        <label className="workspace-field min-w-0 flex-1">New email address<input type="email" required maxLength={254} value={newEmail} onChange={event => setNewEmail(event.target.value)} /></label>
        <button type="submit" className="workspace-button">Send Verification</button>
      </fieldset>
      <p className="workspace-muted">This simulates email verification without sending email.</p>
    </form>}
    deletion={profile.deleted ? <>
      <p role="status">The simulated account is deleted. Your signed-in Hookstride account and all Test projects are unchanged.</p>
      <button type="button" className="workspace-button" onClick={() => change({ deleted: false })}>Restore Test account</button>
    </> : <>
      <p>Simulate account deletion without signing out, affecting your live account, or clearing any Test projects.</p>
      <button type="button" className="workspace-button workspace-button-danger" disabled={accountDisabled} onClick={() => setConfirm("")}>Delete Account</button>
      {confirm !== null && <SettingsDialog title="Delete Test account" onClose={() => setConfirm(null)}>
        <form onSubmit={(event) => {
          event.preventDefault();
          if (accountDisabled || confirm.trim() !== profile.email) return;
          change({ deleted: true });
          setConfirm(null);
          setName(null);
          setPendingEmail("");
          setNewEmail("");
          setCode("");
          triggerToast("Test account deleted", "Your signed-in account and Test projects were not changed.");
        }}>
          <p>Only the mock account will be marked deleted. Type <strong className="break-all">{profile.email}</strong> to confirm. You can restore it from this page.</p>
          <label className="workspace-field">Confirm Test email<input autoComplete="off" value={confirm} onChange={event => setConfirm(event.target.value)} /></label>
          <div className="workspace-actions">
            <button type="button" className="workspace-button workspace-button-alt" onClick={() => setConfirm(null)}>Cancel</button>
            <button type="submit" className="workspace-button workspace-button-danger" disabled={confirm.trim() !== profile.email}>Delete Test account</button>
          </div>
        </form>
      </SettingsDialog>}
    </>}
  />;
}
