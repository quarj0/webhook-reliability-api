"use client";

import { useRouter } from "next/navigation";
import { useRef, useState } from "react";

import { invitationFailure } from "@/lib/workspace-invitation";

export function AcceptInvitation({ token }: { token: string }) {
  const router = useRouter();
  const working = useRef(false);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<ReturnType<
    typeof invitationFailure
  > | null>(null);

  async function accept() {
    if (working.current) return;
    working.current = true;
    setBusy(true);
    setFeedback(null);
    try {
      const result = await fetch("/api/control/workspaces/invitations/accept", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token }),
      });
      if (result.status === 401) {
        setFeedback(invitationFailure(401, null));
        return;
      }
      if (!result.ok) {
        const body: unknown = await result.json().catch(() => null);
        setFeedback(invitationFailure(result.status, body));
        return;
      }
      router.replace("/dashboard");
      router.refresh();
    } catch {
      setFeedback(invitationFailure(503, null));
    } finally {
      working.current = false;
      setBusy(false);
    }
  }

  async function switchAccount() {
    if (working.current) return;
    working.current = true;
    setBusy(true);
    try {
      const response = await fetch("/api/auth/logout", { method: "POST" });
      if (!response.ok) throw new Error("Could not sign out.");
      window.location.replace(
        "/login?next=" + encodeURIComponent("/app/invitations/accept/?token=" + token),
      );
    } catch {
      setFeedback({
        message: "Could not sign out. Please try again.",
        switchAccount: true,
      });
      working.current = false;
      setBusy(false);
    }
  }

  return (
    <div className="mt-8">
      {feedback && (
        <p className="hs-invite-feedback" role="alert">
          {feedback.message}
        </p>
      )}
      <button className="btn" disabled={busy} onClick={() => void accept()}>
        {busy ? "Please wait…" : "Accept invitation"}
      </button>
      {feedback?.switchAccount && (
        <button
          className="btn secondary mt-3"
          type="button"
          disabled={busy}
          onClick={() => void switchAccount()}
        >
          Sign out and use the invited email
        </button>
      )}
    </div>
  );
}
