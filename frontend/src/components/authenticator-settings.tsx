"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";

export function AuthenticatorSettings({
  enabled,
  canDisable,
  onUpdated,
  dashboard = false,
}: {
  enabled: boolean;
  canDisable: boolean;
  onUpdated?: () => void;
  dashboard?: boolean;
}) {
  const router = useRouter();
  const primary = dashboard
    ? "rounded-lg bg-indigo-600 px-3 py-2 text-xs font-semibold text-white hover:bg-indigo-500 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-300 disabled:opacity-50"
    : "workspace-button";
  const secondary = dashboard
    ? "rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs font-medium text-zinc-100 hover:bg-zinc-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-300 disabled:opacity-50"
    : "workspace-button workspace-button-alt";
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
          className={primary}
          disabled={busy}
          onClick={() => void update("enable")}
        >
          {busy ? "Starting setup…" : "Turn on two-step verification"}
        </button>
      ) : (
        canDisable &&
        (confirming ? (
          <form
            className={dashboard ? "space-y-2" : "workspace-form-grid"}
            onSubmit={(event) => void update("disable", event)}
          >
            <label className={dashboard ? "block space-y-1 text-zinc-300" : "workspace-field"}>
              <span>Current authenticator or recovery code</span>
              <input
                className={dashboard ? "block w-full rounded-lg border border-zinc-700 bg-[#09090b] px-3 py-2 text-zinc-100" : undefined}
                value={code}
                onChange={(event) => setCode(event.target.value)}
                required
                minLength={6}
                maxLength={32}
                autoComplete="one-time-code"
                disabled={busy}
              />
            </label>
            <p className={dashboard ? "text-zinc-400" : "workspace-muted workspace-full"}>
              Turning off your authenticator revokes recovery codes and signs
              out other sessions.
            </p>
            <div className={dashboard ? "flex flex-wrap gap-2" : "workspace-actions workspace-full"}>
              <button
                type="submit"
                disabled={busy}
                className={primary}
              >
                {busy ? "Verifying…" : "Confirm turn off"}
              </button>
              <button
                type="button"
                disabled={busy}
                className={secondary}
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
            className={secondary}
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
        <p role="status" className={dashboard ? "text-zinc-300" : "workspace-note"}>
          {feedback}
        </p>
      )}
    </>
  );
}
