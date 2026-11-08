"use client";

import { useEffect, useState } from "react";

type ProbeName = "frontend" | "api" | "readiness" | "delivery";
type Health = {
  current: "up" | "down" | "unknown";
  availability_percent: number | null;
  coverage_percent: number;
};
type History = {
  available: boolean;
  checked_at: string | null;
  services: Record<ProbeName, Health>;
  incidents: {
    service: ProbeName;
    opened_at: string;
    resolved_at: string | null;
  }[];
};

const labels: Record<ProbeName, string> = {
  frontend: "Website",
  api: "API",
  readiness: "Event acceptance",
  delivery: "Delivery",
};
const names = ["frontend", "api", "readiness", "delivery"] as const;

function formatted(value: string) {
  return new Date(value).toLocaleString("en-GB", {
    timeZone: "UTC", dateStyle: "medium", timeStyle: "short",
  }) + " UTC";
}

export function IncidentHistory() {
  const [history, setHistory] = useState<History | null>(null);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/public-incident-history", {
      cache: "no-store", signal: controller.signal,
    })
      .then(async (response) => response.ok ? await response.json() : null)
      .then((value: unknown) => {
        if (controller.signal.aborted) return;
        const result = value as History | null;
        setHistory(result?.available && Array.isArray(result.incidents) ? result : null);
      })
      .catch(() => {
        if (!controller.signal.aborted) setHistory(null);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, []);

  return (
    <section className="status-explainer" aria-labelledby="incident-history-title">
      <h2 id="incident-history-title">Independent incident history</h2>
      {!history ? (
        <p role="status">
          {loading ? "Checking independent history…" :
            "Independent historical monitoring is not available yet. Current status is shown above."}
        </p>
      ) : (
        <>
          <p>
            External checks recorded at {formatted(history.checked_at!)}.
            These are observations, not an uptime guarantee or SLA.
          </p>
          <div className="integration-table-scroll">
            <table>
              <thead>
                <tr><th scope="col">Service</th><th scope="col">Current</th>
                  <th scope="col">30-day observations</th></tr>
              </thead>
              <tbody>
                {names.map((name) => (
                  <tr key={name}>
                    <th scope="row">{labels[name]}</th>
                    <td>{history.services[name]?.current === "up" ? "Available" :
                      history.services[name]?.current === "down" ? "Issue detected" : "Unknown"}</td>
                    <td>
                      {history.services[name]?.availability_percent === null ||
                       history.services[name]?.availability_percent === undefined
                        ? "Insufficient data"
                        : history.services[name].availability_percent.toFixed(2) + "% observed"}
                      {" · "}{history.services[name]?.coverage_percent.toFixed(1)}% coverage
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <h3>Recent incidents</h3>
          {history.incidents.length === 0 ? (
            <p>No incidents have been recorded in the available history.
              This is not proof that no outage occurred.</p>
          ) : (
            <ol>
              {history.incidents.slice(0, 10).map((incident, index) => (
                <li key={index}>
                  <strong>{labels[incident.service]}</strong> — Opened{" "}
                  {formatted(incident.opened_at)}.{" "}
                  {incident.resolved_at
                    ? "Resolved " + formatted(incident.resolved_at)
                    : "Unresolved in the latest history."}
                </li>
              ))}
            </ol>
          )}
          <p className="muted">
            Missing external samples are unknown, not counted as uptime.
            Percentages are hidden until sufficient coverage exists.
          </p>
        </>
      )}
    </section>
  );
}
