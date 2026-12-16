"use client";

import { RotateCcw } from "lucide-react";
import { SettingsDialog } from "@/components/settings-dialog";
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
  iconOnly = false,
  onReplayed,
}: {
  projectId: string;
  eventId: string;
  label?: string;
  className?: string;
  iconOnly?: boolean;
  onReplayed?: (id: string) => void;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [unconfirmed, setUnconfirmed] = useState(false);
  const pending = useRef(false);

  async function replay() {
    if (pending.current || unconfirmed) return;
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
      setConfirmOpen(false);
      if (onReplayed) {
        onReplayed(data.id);
      } else {
        router.push("/dashboard/projects/" + projectId + "/events/" + data.id);
        router.refresh();
      }
    } catch {
      setUnconfirmed(true);
      setConfirmOpen(false);
      toast.error("Replay not confirmed. Check delivery logs before attempting another replay.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }
  return (
    <div>
      <button type="button" aria-haspopup="dialog" aria-label={iconOnly ? label : undefined} title={label}
        disabled={busy || unconfirmed} onClick={() => setConfirmOpen(true)} className={className}>
        {iconOnly ? <RotateCcw size={16} aria-hidden="true" /> : busy ? "Replaying…" : unconfirmed ? "Replay unconfirmed" : label}
      </button>
      {confirmOpen && <SettingsDialog title="Replay delivery?" busy={busy} onClose={() => setConfirmOpen(false)}>
        <p>This creates a new Live delivery to the same destination and counts toward your event allowance.</p>
        <div className="workspace-actions">
          <button type="button" className="workspace-button workspace-button-alt" autoFocus disabled={busy} onClick={() => setConfirmOpen(false)}>Cancel</button>
          <button type="button" className="workspace-button" disabled={busy || unconfirmed} onClick={() => void replay()}>
            {busy ? "Replaying…" : "Confirm replay"}
          </button>
        </div>
      </SettingsDialog>}
    </div>
  );
}
