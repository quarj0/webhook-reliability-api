"use client";

import toast from "react-hot-toast";

import { useRouter } from "next/navigation";
import { useState } from "react";

export function AcceptInvitation({ token }: { token: string }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);

  async function accept() {
    setBusy(true);
    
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
        toast.error(
          body.detail || "This invitation is expired or cannot be accepted.",
        );
        return;
      }
      router.replace("/dashboard");
      router.refresh();
    } catch {
      toast.error("Could not connect to the workspace service.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="mt-8">
      
      <button className="btn" disabled={busy} onClick={() => void accept()}>
        {busy ? "Joining…" : "Accept invitation"}
      </button>
    </div>
  );
}
