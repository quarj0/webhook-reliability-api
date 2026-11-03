"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import type { DeliveryEvent, PageResult } from "@/lib/types";

const statuses = ["", "pending", "delivering", "delivered", "failed"] as const;
type Filters = Record<string, string>;

function queryString(filters: Filters, page: number): string {
  const query = new URLSearchParams(filters);
  if (page > 1) query.set("page", String(page));
  return query.toString();
}

export function ActivityResults({
  projectId, initialEvents, initialFilters, initialPage, canExport,
}: {
  projectId: string;
  initialEvents: PageResult<DeliveryEvent>;
  initialFilters: Filters;
  initialPage: number;
  canExport: boolean;
}) {
  const [events, setEvents] = useState(initialEvents);
  const [filters, setFilters] = useState<Filters>(initialFilters);
  const [page, setPage] = useState(initialPage);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const inflight = useRef<AbortController | null>(null);
  const baseLink = "/dashboard/projects/" + projectId + "/events";

  async function load(nextFilters: Filters, nextPage: number, updateHistory = true) {
    inflight.current?.abort();
    const controller = new AbortController();
    inflight.current = controller;
    setBusy(true);
    setError("");
    const query = queryString(nextFilters, nextPage);
    try {
      const response = await fetch(
        "/api/projects/" + projectId + "/events" + (query ? "?" + query : ""),
        { signal: controller.signal, cache: "no-store" },
      );
      if (!response.ok) throw new Error("Could not refresh activity. Please try again.");
      const result = (await response.json()) as PageResult<DeliveryEvent>;
      if (controller.signal.aborted) return;
      setEvents(result);
      setFilters(nextFilters);
      setPage(nextPage);
      // The search form lives in the server parent and keeps an uncontrolled
      // defaultValue. Synchronize it so Apply filters never silently resets
      // the status chosen in these in-place tabs or via browser history.
      const statusInput = document.querySelector<HTMLSelectElement>(
        'form.activity-filter-grid select[name="status"]',
      );
      if (statusInput) statusInput.value = nextFilters.status ?? "";
      if (updateHistory) {
        // This updates the address bar without triggering RSC navigation or scroll-to-top.
        window.history.pushState(null, "", baseLink + (query ? "?" + query : ""));
      }
    } catch (reason) {
      if (!controller.signal.aborted) {
        setError(reason instanceof Error ? reason.message : "Could not refresh activity.");
      }
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  useEffect(() => {
    const onBackForward = () => {
      const params = new URLSearchParams(window.location.search);
      const nextPage = Math.max(1, Number(params.get("page")) || 1);
      params.delete("page");
      void load(Object.fromEntries(params.entries()), nextPage, false);
    };
    window.addEventListener("popstate", onBackForward);
    return () => {
      window.removeEventListener("popstate", onBackForward);
      inflight.current?.abort();
    };
    // The projectId, baseLink and initial state are fixed for this mounted page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);

  const selected = filters.status ?? "";
  const exportQuery = new URLSearchParams(filters);
  const exportBase = "/api/projects/" + projectId + "/events/export?";
  const exportLink = (format: string) => {
    const params = new URLSearchParams(exportQuery);
    params.set("export_type", format);
    return exportBase + params.toString();
  };

  return (
    <section className="workspace-card" aria-labelledby="activity-results" aria-busy={busy}>
      <div className="workspace-card-head">
        <div>
          <h2 id="activity-results">Delivery activity</h2>
          <p aria-live="polite">{events.count.toLocaleString()} matching events</p>
        </div>
        {canExport && (
          <div className="activity-export-actions">
            {events.count > 0 ? (
              <>
                <a className="workspace-button workspace-button-alt" href={exportLink("csv")}>
                  Export CSV
                </a>
                <a className="workspace-button workspace-button-alt" href={exportLink("json")}>
                  Export JSON
                </a>
              </>
            ) : (
              <span className="workspace-muted">Nothing to export</span>
            )}
          </div>
        )}
      </div>
      <nav className="workspace-filter" aria-label="Filter delivery status">
        {statuses.map((status) => (
          <button
            key={status || "all"}
            type="button"
            disabled={busy}
            aria-pressed={selected === status}
            className={"workspace-filter-link" + (selected === status ? " is-current" : "")}
            style={{
              background: selected === status ? "var(--soft)" : "transparent",
              cursor: busy ? "wait" : "pointer",
              fontFamily: "inherit",
            }}
            onClick={() => {
              if (status === selected) return;
              const next = { ...filters };
              if (status) next.status = status;
              else delete next.status;
              void load(next, 1);
            }}
          >
            {status ? status[0].toUpperCase() + status.slice(1) : "All"}
          </button>
        ))}
      </nav>
      {error && <p role="alert" className="error">{error}</p>}
      {busy && <p className="workspace-muted" role="status">Updating activity…</p>}
      {events.results.length ? (
        <div className="workspace-scroll">
          <table className="workspace-table activity-table">
            <thead>
              <tr>
                <th>Event</th><th>Origin</th><th>Destination</th>
                <th>Status</th><th>Attempts</th><th>Created (UTC)</th><th>Details</th>
              </tr>
            </thead>
            <tbody>
              {events.results.map((event) => (
                <tr key={event.id}>
                  <td data-label="Event">
                    <strong>{event.event_type}</strong>
                    <code className="workspace-muted activity-id">{event.id}</code>
                  </td>
                  <td data-label="Origin">{event.origin}</td>
                  <td data-label="Destination">{event.destination_name}</td>
                  <td data-label="Status">
                    <span className={"activity-status status-" + event.status}>{event.status}</span>
                  </td>
                  <td data-label="Attempts">{event.attempt_count}</td>
                  <td data-label="Created">
                    {new Date(event.created_at).toLocaleString("en-GB", {
                      timeZone: "UTC", dateStyle: "medium", timeStyle: "short",
                    })}
                  </td>
                  <td data-label="Details">
                    <Link className="workspace-back" href={baseLink + "/" + event.id}>
                      Inspect →
                    </Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="workspace-empty">No deliveries match the selected filters.</div>
      )}
      <nav className="workspace-pagination" aria-label="Event pages">
        {page > 1 ? (
          <button type="button" className="workspace-button workspace-button-alt"
            disabled={busy} onClick={() => void load(filters, page - 1)}>
            ← Previous
          </button>
        ) : <span />}
        <span className="workspace-muted">Page {page} · {events.count} events</span>
        {events.next ? (
          <button type="button" className="workspace-button workspace-button-alt"
            disabled={busy} onClick={() => void load(filters, page + 1)}>
            Next →
          </button>
        ) : <span />}
      </nav>
    </section>
  );
}
