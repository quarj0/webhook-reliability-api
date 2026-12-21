"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";

export function AuthenticatorSettings({
  enabled,
  canDisable,
  onUpdated,
}: {
  enabled: boolean;
  canDisable: boolean;
  onUpdated?: () => void;
}) {
  const router = useRouter();
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [code, setCode] = useState("");
  const [feedback, setFeedback] = useState("");

  async function update(
    action: "enable" | "disable",
    event?: FormEvent<HTMLFormElement>,
  ) {
    event?.preventDefault();
    if (busy) return;
    setBusy(true);
    setFeedback("");
    try {
      const response = await fetch("/api/auth/mfa/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action,
          code: action === "disable" ? code.trim() : undefined,
        }),
      });
      const result = (await response.json()) as {
        success?: boolean;
        detail?: string;
      };
      if (!response.ok || !result.success) {
        setFeedback(
          result.detail || "Could not update authenticator settings.",
        );
        return;
      }
      if (action === "enable") {
        router.push("/mfa?settings=1");
      } else {
        setCode("");
        setConfirming(false);
        setFeedback("Two-step verification is off.");
        if (onUpdated) onUpdated();
        else router.refresh();
      }
    } catch {
      setFeedback("The security service is temporarily unavailable.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {!enabled ? (
        <button
          type="button"
          className="workspace-button"
          disabled={busy}
          onClick={() => void update("enable")}
        >
          {busy ? "Starting setup…" : "Turn on two-step verification"}
        </button>
      ) : (
        canDisable &&
        (confirming ? (
          <form
            className="workspace-form-grid"
            onSubmit={(event) => void update("disable", event)}
          >
            <label className="workspace-field">
              <span>Current authenticator or recovery code</span>
              <input
                value={code}
                onChange={(event) => setCode(event.target.value)}
                required
                minLength={6}
                maxLength={32}
                autoComplete="one-time-code"
                disabled={busy}
              />
            </label>
            <p className="workspace-muted workspace-full">
              Turning off your authenticator revokes recovery codes and signs
              out other sessions.
            </p>
            <div className="workspace-actions workspace-full">
              <button
                type="submit"
                disabled={busy}
                className="workspace-button"
              >
                {busy ? "Verifying…" : "Confirm turn off"}
              </button>
              <button
                type="button"
                disabled={busy}
                className="workspace-button workspace-button-alt"
                onClick={() => {
                  setConfirming(false);
                  setCode("");
                  setFeedback("");
                }}
              >
                Cancel
              </button>
            </div>
          </form>
        ) : (
          <button
            type="button"
            className="workspace-button workspace-button-alt"
            onClick={() => {
              setConfirming(true);
              setFeedback("");
            }}
          >
            Turn off two-step verification
          </button>
        ))
      )}
      {feedback && (
        <p role="status" className="workspace-note">
          {feedback}
        </p>
      )}
    </>
  );
}
