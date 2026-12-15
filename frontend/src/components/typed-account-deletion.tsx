"use client";

import { useRef, useState } from "react";
import { SettingsDialog } from "@/components/settings-dialog";

export function TypedAccountDeletion({ email }: { email: string }) {
  const [open, setOpen] = useState(false);
  const [confirmation, setConfirmation] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const inFlight = useRef(false);

  async function remove() {
    if (inFlight.current || confirmation !== email) return;
    inFlight.current = true;
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/account/deletion", {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirmation_email: confirmation }),
      });
      if (response.status === 202) {
        window.location.replace("/account/deletion/complete");
        return;
      }
      const result = await response.json().catch(() => null);
      setError(typeof result?.detail === "string" ? result.detail : "Could not delete your account. Try again.");
    } catch {
      setError("Could not reach Hookstride. Try again.");
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return <>
    <button type="button" className="workspace-button workspace-button-danger"
      onClick={() => { setConfirmation(""); setError(""); setOpen(true); }}>Delete account</button>
    {open && <SettingsDialog title="Delete account" busy={busy} onClose={() => setOpen(false)}>
      <p>Your account and personal workspaces will be permanently deleted. You will be signed out of all devices.</p>
      <form onSubmit={event => { event.preventDefault(); void remove(); }}>
        <label className="workspace-field" htmlFor="delete-account-confirmation">
          Type <strong>{email}</strong> to confirm deletion.
          <input id="delete-account-confirmation" value={confirmation} onChange={event => setConfirmation(event.target.value)}
            autoComplete="off" spellCheck={false} disabled={busy} autoFocus />
        </label>
        {error && <p role="alert" className="error">{error}</p>}
        <div className="workspace-actions">
          <button type="submit" className="workspace-button workspace-button-danger" disabled={busy || confirmation !== email}>
            {busy ? "Deleting…" : "Permanently delete account"}
          </button>
          <button type="button" className="workspace-button workspace-button-alt" disabled={busy} onClick={() => setOpen(false)}>Cancel</button>
        </div>
      </form>
    </SettingsDialog>}
  </>;
}
