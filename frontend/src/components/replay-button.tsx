"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

export function ReplayButton({
  projectId,
  eventId,
}: {
  projectId: string;
  eventId: string;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function replay() {
    if (
      !window.confirm(
        "Replay this event? It will create a new delivery and count toward your quota.",
      )
    )
      return;
    setBusy(true);
    setError("");
    try {
      const response = await fetch(
        "/api/projects/" + projectId + "/events/" + eventId + "/replay",
        { method: "POST" },
      );
      const data = (await response.json()) as { id?: string; detail?: string };
      if (!response.ok || !data.id) {
        setError(data.detail ?? "Replay failed.");
        return;
      }
      router.push("/dashboard/projects/" + projectId + "/events/" + data.id);
      router.refresh();
    } catch {
      setError("The replay service is unavailable.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div>
      {error && (
        <p role="alert" className="error mb-3">
          {error}
        </p>
      )}
      <button disabled={busy} onClick={() => void replay()} className="btn">
        {busy ? "Replaying…" : "Replay event"}
      </button>
    </div>
  );
}
