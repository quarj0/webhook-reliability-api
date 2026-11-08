"use client";

import toast from "react-hot-toast";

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

  async function replay() {
    if (
      !window.confirm(
        "Replay this event? It will create a new delivery and count toward your quota.",
      )
    )
      return;
    setBusy(true);
    
    try {
      const response = await fetch(
        "/api/projects/" + projectId + "/events/" + eventId + "/replay",
        { method: "POST" },
      );
      const data = (await response.json()) as { id?: string; detail?: string };
      if (!response.ok || !data.id) {
        toast.error(data.detail ?? "Replay failed.");
        return;
      }
      router.push("/dashboard/projects/" + projectId + "/events/" + data.id);
      router.refresh();
    } catch {
      toast.error("The replay service is unavailable.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div>
      
      <button disabled={busy} onClick={() => void replay()} className="btn">
        {busy ? "Replaying…" : "Replay event"}
      </button>
    </div>
  );
}
