"use client";

import { useEffect, useState } from "react";

import { inspectorTime, attemptDuration, attemptTimingLabel } from "@/lib/inspector-display";
import type {
  DeliveryAttempt,
  DeliveryEvent,
  DeliveryEventDetail,
} from "@/lib/types";

type Row = Pick<
  DeliveryAttempt,
  "attempt_number" | "created_at" | "status_code" | "error"
> & {
  eventId: string;
  eventType: string;
  duration: string;
  timingLabel: string;
};
type Result = { snapshot: string; rows: Row[]; unavailable: boolean };

export function ActivityAttempts({
  projectId,
  events,
  inspect,
}: {
  projectId: string;
  events: DeliveryEvent[];
  inspect: (id: string, attempt: number) => void;
}) {
  const snapshot = JSON.stringify(
    events
      .filter((event) => event.attempt_count > 0)
      .map((event) => [event.id, event.event_type, event.attempt_count]),
  );
  const [result, setResult] = useState<Result>();
  useEffect(() => {
    const controller = new AbortController();
    const visible = JSON.parse(snapshot) as [string, string, number][];
    async function readAttempts() {
      const rows: Row[] = [];
      let unavailable = false;
      for (
        let offset = 0;
        offset < visible.length && !controller.signal.aborted;
        offset += 4
      ) {
        await Promise.all(
          visible
            .slice(offset, offset + 4)
            .map(async ([eventId, eventType]) => {
              try {
                const response = await fetch(
                  `/api/projects/${projectId}/events/${eventId}`,
                  {
                    cache: "no-store",
                    signal: controller.signal,
                  },
                );
                if (!response.ok)
                  throw new Error("Attempt history unavailable.");
                const event: DeliveryEventDetail = await response.json();
                rows.push(
                  ...event.attempts.map((attempt) => ({
                    eventId,
                    eventType,
                    attempt_number: attempt.attempt_number,
                    created_at: attempt.created_at,
                    status_code: attempt.status_code,
                    error: attempt.error,
                    duration: attemptDuration(attempt),
                    timingLabel: attemptTimingLabel(attempt),
                  })),
                );
              } catch {
                unavailable = true;
              }
            }),
        );
      }
      if (!controller.signal.aborted) {
        rows.sort((a, b) => b.created_at.localeCompare(a.created_at));
        setResult({ snapshot, rows, unavailable });
      }
    }
    void readAttempts();
    return () => controller.abort();
  }, [projectId, snapshot]);

  if (result?.snapshot !== snapshot)
    return (
      <p className="workspace-empty" role="status">
        Loading attempts…
      </p>
    );
  return (
    <>
      {result.unavailable && (
        <p className="workspace-muted" role="status">
          Some attempts could not be loaded.
        </p>
      )}
      {result.rows.length === 0 ? (
        <p className="workspace-empty">No attempts on this delivery page.</p>
      ) : (
        <div className="inspector-table-scroll inspector-records-scroll">
          <table className="inspector-table inspector-record-table" role="table" aria-label="Attempt records">
            <thead role="rowgroup">
              <tr role="row">
                <th scope="col" role="columnheader">Time (UTC)</th>
                <th scope="col" role="columnheader">Event</th>
                <th scope="col" role="columnheader">Attempt</th>
                <th scope="col" role="columnheader">HTTP</th>
                <th scope="col" role="columnheader">Timing</th>
                <th scope="col" role="columnheader">Outcome</th>
              </tr>
            </thead>
            <tbody role="rowgroup">
              {result.rows.map((attempt) => (
                <tr role="row" key={attempt.eventId + ":" + attempt.attempt_number}>
                  <td role="cell" data-field="time"><span className="inspector-cell-label" aria-hidden="true">Time (UTC)</span>{inspectorTime(attempt.created_at)}</td>
                  <td role="cell" data-field="event">
                    <button
                      type="button"
                      className="inspector-row-link"
                      onClick={() =>
                        inspect(attempt.eventId, attempt.attempt_number)
                      }
                    >
                      {attempt.eventType}
                    </button>
                  </td>
                  <td role="cell" data-field="attempts"><span className="inspector-cell-label" aria-hidden="true">Attempt</span>{attempt.attempt_number}</td>
                  <td role="cell" data-field="status"><span className="inspector-cell-label" aria-hidden="true">HTTP</span>{attempt.status_code ?? "—"}</td>
                  <td role="cell" data-field="duration" title={attempt.timingLabel}><span className="inspector-cell-label" aria-hidden="true">Timing</span>{attempt.duration} <small>{attempt.timingLabel}</small></td>
                  <td role="cell" data-field="outcome">
                    <span className="inspector-cell-label" aria-hidden="true">Outcome</span>
                    {attempt.error ||
                      (attempt.status_code
                        ? "HTTP " + attempt.status_code
                        : "—")}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
