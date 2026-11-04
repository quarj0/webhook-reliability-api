"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

export function AcceptInvitation({ token }: { token: string }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function accept() {
    setBusy(true);
    setError("");
    try {
      const result = await fetch("/api/control/workspaces/invitations/accept", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token }),
      });
      const body = (await result.json()) as { detail?: string };
      if (result.status === 401) {
        router.replace(
          "/login?next=" +
            encodeURIComponent("/app/invitations/accept/?token=" + token),
        );
        return;
      }
      if (!result.ok) {
        setError(
          body.detail || "This invitation is expired or cannot be accepted.",
        );
        return;
      }
      router.replace("/dashboard");
      router.refresh();
    } catch {
      setError("Could not connect to the workspace service.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="mt-8">
      {error && (
        <p role="alert" className="error mb-4">
          {error}
        </p>
      )}
      <button className="btn" disabled={busy} onClick={() => void accept()}>
        {busy ? "Joining…" : "Accept invitation"}
      </button>
    </div>
  );
}
