"use client";

import toast from "react-hot-toast";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { InspectorFilter, type InspectorField } from "./inspector-filter";
import { DeliveryInspector } from "@/components/delivery-inspector";
import { deliveryTimeLabel } from "@/lib/delivery-time";
import type { DeliveryEvent, PageResult } from "@/lib/types";

const statuses = ["", "pending", "delivering", "delivered", "failed"] as const;
type Filters = Record<string, string>;

function queryString(filters: Filters, page: number): string {
  const query = new URLSearchParams(filters);
  if (page > 1) query.set("page", String(page));
  return query.toString();
}

export function ActivityResults({
  projectId, initialEvents, initialFilters, initialPage, canExport, fields,
}: {
  projectId: string;
  initialEvents: PageResult<DeliveryEvent>;
  initialFilters: Filters;
  initialPage: number;
  canExport: boolean;
  fields: InspectorField[];
}) {
  const [events, setEvents] = useState(initialEvents);
  const [filters, setFilters] = useState<Filters>(initialFilters);
  const [page, setPage] = useState(initialPage);
  const [busy, setBusy] = useState(false);
  const [refreshFailed, setRefreshFailed] = useState(false);
  const [live, setLive] = useState(true);
  const [inspectedId, setInspectedId] = useState<string | null>(null);

  const inflight = useRef<AbortController | null>(null);
  const baseLink = "/dashboard/projects/" + projectId + "/events";

  async function load(nextFilters: Filters, nextPage: number, updateHistory = true) {
    inflight.current?.abort();
    const controller = new AbortController();
    inflight.current = controller;
    setBusy(true);
    
    const query = queryString(nextFilters, nextPage);
    try {
      const response = await fetch(
        "/api/projects/" + projectId + "/events" + (query ? "?" + query : ""),
        { signal: controller.signal, cache: "no-store" },
      );
      if (!response.ok) throw new Error("Could not refresh the delivery logs. Please try again.");
      const result = (await response.json()) as PageResult<DeliveryEvent>;
      if (controller.signal.aborted) return;
      setEvents(result);
      setRefreshFailed(false);
      setFilters(nextFilters);
      setPage(nextPage);
      if (updateHistory) {
        // This updates the address bar without triggering RSC navigation or scroll-to-top.
        window.history.pushState(null, "", baseLink + (query ? "?" + query : ""));
      }
    } catch (reason) {
      if (!controller.signal.aborted) {
        setRefreshFailed(true);
        toast.error(reason instanceof Error ? reason.message : "Could not refresh the delivery logs.");
      }
    } finally {
      if (inflight.current === controller) inflight.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  useEffect(() => {
    let active = true;
    const fromLocation = () => {
      const params = new URLSearchParams(window.location.search);
      const rawPage = Number(params.get("page") || "1");
      const nextPage = Number.isSafeInteger(rawPage) && rawPage > 0 && rawPage <= 9999
        ? rawPage : 1;
      params.delete("page");
      const supported = new Set([
        "page_size", "q", "status", "event_type", "endpoint", "origin", "source_id",
        "http_status", "from_date", "to_date",
      ]);
      const nextFilters = Object.fromEntries(
        [...params.entries()].filter(([key, value]) =>
          supported.has(key) && value.length <= 160,
        ),
      );
      nextFilters.page_size ||= "5";
      return { nextFilters, nextPage };
    };
    const onBackForward = () => {
      const { nextFilters, nextPage } = fromLocation();
      void load(nextFilters, nextPage, false);
    };
    window.addEventListener("popstate", onBackForward);

    // Next.js/Vinext may restore a cached RSC payload after navigating away.
    // Such payloads can contain older initial filters than the browser URL.
    // Reconcile on mount, because that transition can occur before our
    // popstate listener has been registered.
    const { nextFilters, nextPage } = fromLocation();
    const sameFilters = [
      ...new Set([...Object.keys(initialFilters), ...Object.keys(nextFilters)]),
    ].every((key) => (initialFilters[key] ?? "") === (nextFilters[key] ?? ""));
    if (nextPage !== initialPage || !sameFilters) {
      queueMicrotask(() => {
        if (active) void load(nextFilters, nextPage, false);
      });
    }
    return () => {
      active = false;
      window.removeEventListener("popstate", onBackForward);
      inflight.current?.abort();
    };
    // The project and initial server snapshot are fixed for this mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);

  // Keep the currently selected activity filters and page updated without
  // forcing navigation or showing a loading spinner on every refresh.
  useEffect(() => {
    if (!live || inspectedId) return;
    let active = true;
    let pending: AbortController | null = null;

    const refresh = async () => {
      if (!active || busy || pending || inflight.current || document.visibilityState !== "visible") {
        return;
      }
      const controller = new AbortController();
      pending = controller;
      const timeout = window.setTimeout(() => {
        if (active) setRefreshFailed(true);
        controller.abort();
      }, 8_000);
      try {
        const query = queryString(filters, page);
        const response = await fetch(
          "/api/projects/" + projectId + "/events" + (query ? "?" + query : ""),
          { cache: "no-store", signal: controller.signal },
        );
        if (!response.ok) throw new Error("Activity refresh unavailable.");
        const latest = (await response.json()) as PageResult<DeliveryEvent>;
        if (!Array.isArray(latest.results)) throw new Error("Activity refresh unavailable.");
        if (active && !controller.signal.aborted && Array.isArray(latest.results)) {
          setEvents(latest);
          setRefreshFailed(false);
        }
      } catch {
        // Preserve the last known good list during transient network failures.
        if (active && !controller.signal.aborted) setRefreshFailed(true);
      } finally {
        window.clearTimeout(timeout);
        if (pending === controller) pending = null;
      }
    };

    const interval = window.setInterval(() => { void refresh(); }, 12_000);
    const onVisible = () => {
      if (document.visibilityState === "visible") void refresh();
    };
    window.addEventListener("focus", onVisible);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      active = false;
      window.clearInterval(interval);
      window.removeEventListener("focus", onVisible);
      document.removeEventListener("visibilitychange", onVisible);
      pending?.abort();
    };
  }, [projectId, filters, page, busy, live, inspectedId]);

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
          <h2 id="activity-results">Delivery inspector</h2>
          <p aria-live="polite">{events.count.toLocaleString()} matching events</p>
        </div>
        <div className="activity-export-actions">
          <button type="button" className="workspace-button workspace-button-alt"
            onClick={() => setLive((current) => !current)}>
            {live ? "Pause live updates" : "Resume live updates"}
          </button>
          {canExport && (
            events.count > 0 ? (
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
            )
          )}
        </div>
      </div>
      {canExport && events.count > 200 && (
        <p className="workspace-muted" role="note">
          {events.count > 2000
            ? "Exports are limited to 200 matching events in JSON and 2,000 in CSV."
            : "JSON exports include at most 200 matching events; CSV includes up to 2,000."}
          {" "}Narrow your filters to avoid incomplete downloads.
        </p>
      )}
      <InspectorFilter fields={fields} filters={filters} apply={next => void load(next, 1)}/>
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
      
      {busy && <p className="workspace-muted" role="status">Updating activity…</p>}
      {live && refreshFailed && <p className="workspace-muted" role="status">
        Live updates are unavailable. Showing the last available activity; updates retry automatically.
      </p>}
      {events.results.length ? (
        <div className="workspace-scroll">
          <table className="workspace-table activity-table">
            <thead>
              <tr>
                <th scope="col">Event</th><th scope="col">Origin</th><th scope="col">Destination</th>
                <th scope="col">Status</th><th scope="col">Attempts</th><th scope="col">Delivery time</th><th scope="col">Created (UTC)</th>
              </tr>
            </thead>
            <tbody>
              {events.results.map((event) => (
                <tr key={event.id}>
                  <td data-label="Event">
                    <Link
                      className="activity-event-link"
                      href={baseLink + "/" + event.id}
                      aria-label={"View delivery details for " + event.event_type + ", " + event.id}
                      prefetch={false}
                      onClick={(click) => {
                        if (click.defaultPrevented || click.button !== 0 || click.metaKey || click.ctrlKey ||
                          click.shiftKey || click.altKey) return;
                        click.preventDefault();
                        setInspectedId(event.id);
                      }}
                    >
                      <strong>{event.event_type}</strong>
                      <code className="workspace-muted activity-id">{event.id}</code>
                    </Link>
                  </td>
                  <td data-label="Origin">{event.origin}</td>
                  <td data-label="Destination">{event.destination_name}</td>
                  <td data-label="Status">
                    <span className={"activity-status status-" + event.status}>{event.status}</span>
                    {event.status === "failed" && !event.next_attempt_at && (
                      <small className="workspace-muted activity-status-note">No retries scheduled</small>
                    )}
                    {event.status === "pending" && event.next_attempt_at && (
                      <small className="workspace-muted activity-status-note">
                        Retry scheduled {new Date(event.next_attempt_at).toLocaleTimeString("en-GB", {
                          timeZone: "UTC", hour: "2-digit", minute: "2-digit", second: "2-digit",
                        })} UTC
                      </small>
                    )}
                  </td>
                  <td data-label="Attempts">{event.attempt_count}</td>
                  <td data-label="Delivery time">{deliveryTimeLabel(event.created_at, event.delivered_at)}</td>
                  <td data-label="Created">
                    {new Date(event.created_at).toLocaleString("en-GB", {
                      timeZone: "UTC", dateStyle: "medium", timeStyle: "medium",
                    })}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="workspace-empty">No deliveries match the selected filters.
          <span className="workspace-empty-hint">Clear a filter or widen the date range to see more results.</span></div>
      )}
      <nav className="workspace-pagination" aria-label="Event pages">
        <select aria-label="Events per page" value={filters.page_size || "5"} disabled={busy}
          onChange={e => void load({...filters, page_size:e.target.value},1)}>
          {[5,10,20,50,100].map(size => <option key={size} value={size}>{size} per page</option>)}
        </select>
        <span className="workspace-muted">Page {page} · {events.count} events</span>

        <button className="workspace-button workspace-button-alt" type="button" aria-label="Previous page"
          disabled={busy || page <= 1} onClick={() => void load(filters,page-1)}>‹</button>
        <button className="workspace-button workspace-button-alt" type="button" aria-label="Next page"
          disabled={busy || !events.next} onClick={() => void load(filters,page+1)}>›</button>
      </nav>
      {inspectedId && <DeliveryInspector key={inspectedId} projectId={projectId} eventId={inspectedId}
        onClose={() => setInspectedId(null)}/>}
    </section>
  );
}
