"use client";

import toast from "react-hot-toast";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { isDeliveryID, replayRejection } from "@/lib/activity-read";

import { useRouter } from "next/navigation";
import { useRef, useState } from "react";

export function ReplayButton({
  projectId,
  eventId,
  label = "Replay event",
  className = "btn",
}: {
  projectId: string;
  eventId: string;
  label?: string;
  className?: string;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [unconfirmed, setUnconfirmed] = useState(false);
  const pending = useRef(false);

  async function replay() {
    if (pending.current || unconfirmed) return;
    if (
      !window.confirm(
        "Replay this event? It will create a new delivery and count toward your quota.",
      )
    )
      return;
    pending.current = true;
    setBusy(true);

    try {
      const response = await boundedBackendRead<{ id?: string; detail?: unknown; code?: unknown }>(signal => fetch(
        "/api/projects/" + projectId + "/events/" + eventId + "/replay",
        { method: "POST", signal },
      ), r => r.json(), 8000, true);
      const data = response?.data;
      if (response && !response.ok) {
        const rejection = replayRejection(response.status, data);
        if (rejection !== null) {
          toast.error(rejection);
          return;
        }
      }
      if (!response?.ok || !isDeliveryID(data?.id)) {
        throw new Error("Unconfirmed replay");
      }
      router.push("/dashboard/projects/" + projectId + "/events/" + data.id);
      router.refresh();
    } catch {
      setUnconfirmed(true);
      toast.error("Replay not confirmed. Check delivery logs before attempting another replay.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }
  return (
    <div>
      <button disabled={busy || unconfirmed} onClick={() => void replay()} className={className}>
        {busy ? "Replaying…" : unconfirmed ? "Replay unconfirmed" : label}
      </button>
    </div>
  );
}
