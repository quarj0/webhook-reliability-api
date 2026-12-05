"use client";

import { useRef, useState } from "react";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { parseDestinationAutoReplay, type DestinationAutoReplay } from "@/lib/destination-auto-replay";

export function DestinationAutoReplaySettings({ projectId, destinationId, initial }: {
  projectId: string;
  destinationId: string;
  initial: DestinationAutoReplay;
}) {
  const [state, setState] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [unconfirmed, setUnconfirmed] = useState(false);
  const [notice, setNotice] = useState("");
  const inFlight = useRef(false);
  const root = "/api/projects/" + projectId + "/destinations/" + destinationId + "/auto-replay";

  async function update(enabled?: boolean) {
    if (inFlight.current || (enabled !== undefined && (unconfirmed || (enabled && !state.auto_replay_available)))) return;
    inFlight.current = true;
    setBusy(true);
    setNotice("");
    try {
      const response = await boundedBackendRead(
        signal => fetch(root, {
          signal, cache: "no-store",
          ...(enabled !== undefined ? {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ auto_replay_enabled: enabled }),
          } : {}),
        }), result => result.json(), 6000,
      );
      const next = parseDestinationAutoReplay(response?.data, destinationId);
      if (!response?.ok || !next || (enabled !== undefined && (next.auto_replay_enabled !== enabled ||
          (enabled && !next.auto_replay_available)))) {
        setUnconfirmed(true);
        setNotice(enabled === undefined ? "Could not confirm the saved preference." : "Change not confirmed. Refresh before trying again.");
        return;
      }
      setState(next);
      setUnconfirmed(false);
      setNotice(enabled === undefined ? "Preference refreshed." : enabled ? "Automatic replay turned on." : "Automatic replay turned off.");
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <section className="workspace-card mt-4" aria-labelledby="destination-auto-replay-heading" aria-busy={busy}>
      <div className="workspace-card-head">
        <div>
          <h2 id="destination-auto-replay-heading">Automatic replay</h2>
          <p className="muted">Off by default. This setting applies only to this destination.</p>
        </div>
        {unconfirmed ? <button type="button" className="workspace-button workspace-button-alt"
          disabled={busy} onClick={() => void update()}>Refresh preference</button> :
          state.auto_replay_available ? <button type="button" role="switch" aria-label="Automatic replay"
            aria-checked={state.auto_replay_enabled} aria-describedby="destination-auto-replay-eligibility"
            className="workspace-button workspace-button-alt delivery-alerts-switch inline-flex min-h-11 items-center gap-2" disabled={busy}
            onClick={() => void update(!state.auto_replay_enabled)}>
            <span aria-hidden="true" className="delivery-alerts-switch-track" />
            <span aria-hidden="true">{state.auto_replay_enabled ? "On" : "Off"}</span>
          </button> : <span className="pill">Unavailable</span>}
      </div>
      {state.auto_replay_available ? <p id="destination-auto-replay-eligibility" className="muted">
        When a later delivery to this destination succeeds, Hookstride makes one extra attempt for eligible events that exhausted retries with an HTTP 5xx response.
        It keeps the original delivery ID. HTTP 4xx failures and failures from before you turned this on are not replayed automatically.
      </p> : <p className="muted">Automatic replay is not available for this destination’s runtime.</p>}
      {!unconfirmed && !state.auto_replay_available && state.auto_replay_enabled &&
        <button type="button" className="workspace-button workspace-button-alt"
          disabled={busy} onClick={() => void update(false)}>Turn off saved preference</button>}
      {notice && <p className="muted" role="status">{notice}</p>}
    </section>
  );
}
