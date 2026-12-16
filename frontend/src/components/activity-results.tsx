"use client";

import toast from "react-hot-toast";

import Link from "next/link";
import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Pause,
  Play,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { isDeliveryID, parseEventPage, readActivity } from "@/lib/activity-read";
import { DashboardInspectorToolbar } from "@/components/dashboard-inspector-toolbar";
import { DashboardInspectorViews } from "./dashboard-inspector-views";
import { ActivityAttempts } from "./activity-attempts";
import { inspectorTime } from "@/lib/inspector-display";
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
  projectId,
  initialEvents,
  initialFilters,
  initialPage,
  canExport,
  canStartFirstWebhook = false,
  fields,
}: {
  projectId: string;
  initialEvents: PageResult<DeliveryEvent> | null;
  initialFilters: Filters;
  initialPage: number;
  canExport: boolean;
  canStartFirstWebhook?: boolean;
  fields: InspectorField[];
}) {
  const [events, setEvents] = useState(() => parseEventPage(initialEvents));
  const [filters, setFilters] = useState<Filters>(initialFilters);
  const [page, setPage] = useState(initialPage);
  const [busy, setBusy] = useState(false);
  const [refreshFailed, setRefreshFailed] = useState(false);
  const [live, setLive] = useState(true);
  const [view, setView] = useState<"Deliveries" | "Attempts">("Deliveries");
  const [inspection, setInspection] = useState<{
    id: string;
    attempt?: number;
  } | null>(null);
  const inspectedId = inspection?.id;

  const inflight = useRef<AbortController | null>(null);
  const projectLink = "/dashboard/projects/" + projectId;
  const baseLink = projectLink + "/events";

  async function load(
    nextFilters: Filters,
    nextPage: number,
    updateHistory = true,
  ) {
    inflight.current?.abort();
    const controller = new AbortController();
    inflight.current = controller;
    setBusy(true);

    const query = queryString(nextFilters, nextPage);
    try {
      const result = await readActivity(
        "/api/projects/" + projectId + "/events" + (query ? "?" + query : ""),
        parseEventPage, controller.signal,
      );
      if (controller.signal.aborted || inflight.current !== controller) return;
      if (!result) throw new Error("Could not refresh the delivery logs. Please try again.");
      setEvents(result);
      setRefreshFailed(false);
      setFilters(nextFilters);
      setPage(nextPage);
      if (updateHistory) {
        // This updates the address bar without triggering RSC navigation or scroll-to-top.
        window.history.pushState(
          null,
          "",
          baseLink + (query ? "?" + query : ""),
        );
      }
    } catch (reason) {
      if (!controller.signal.aborted) {
        setRefreshFailed(true);
        toast.error(
          reason instanceof Error
            ? reason.message
            : "Could not refresh the delivery logs.",
        );
      }
    } finally {
      if (inflight.current === controller) {
        inflight.current = null;
        if (!controller.signal.aborted) setBusy(false);
      }
    }
  }

  useEffect(() => {
    let active = true;
    const fromLocation = () => {
      const params = new URLSearchParams(window.location.search);
      const rawPage = Number(params.get("page") || "1");
      const nextPage =
        Number.isSafeInteger(rawPage) && rawPage > 0 && rawPage <= 9999
          ? rawPage
          : 1;
      params.delete("page");
      const supported = new Set([
        "page_size",
        "q",
        "status",
        "event_type",
        "endpoint",
        "origin",
        "source_id",
        "http_status",
        "from_date",
        "to_date",
      ]);
      const nextFilters = Object.fromEntries(
        [...params.entries()].filter(
          ([key, value]) => supported.has(key) && value.length <= 160,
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
    if (!live || inspectedId || view === "Attempts") return;
    let active = true;
    let pending: AbortController | null = null;

    const refresh = async () => {
      if (
        !active ||
        busy ||
        pending ||
        inflight.current ||
        document.visibilityState !== "visible"
      ) {
        return;
      }
      const controller = new AbortController();
      pending = controller;
      try {
        const query = queryString(filters, page);
        const latest = await readActivity(
          "/api/projects/" + projectId + "/events" + (query ? "?" + query : ""),
          parseEventPage, controller.signal,
        );
        if (!latest) throw new Error("Activity refresh unavailable.");
        if (
          active &&
          !controller.signal.aborted && !inflight.current
        ) {
          setEvents(latest);
          setRefreshFailed(false);
        }
      } catch {
        // Preserve the last known good list during transient network failures.
        if (active && !controller.signal.aborted) setRefreshFailed(true);
      } finally {
        if (pending === controller) pending = null;
      }
    };

    const interval = window.setInterval(() => {
      void refresh();
    }, 12_000);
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
  }, [projectId, filters, page, busy, live, inspectedId, view]);

  const selected = filters.status ?? "";
  const hasFilters = Object.entries(filters).some(
    ([key, value]) => key !== "page_size" && value,
  );
  const exportFields = fields.filter(field => filters[field.key]);
  const exportEnabled = canExport && isDeliveryID(projectId) && Boolean(events && events.count > 0);
  const exportAction = exportEnabled ? `/api/projects/${projectId}/events/export` : undefined;

  return (
    <section
      className="inspector-results"
      aria-label="Delivery results"
      aria-busy={busy}
    >
      <DashboardInspectorViews current={view} onChange={setView} />
      <DashboardInspectorToolbar primary={<>
        <div className="hs-inspector-filter-slot">
          <InspectorFilter fields={fields} filters={filters} apply={(next) => void load(next, 1)} />
        </div>
        <select aria-label="Search scope" value="indexed" disabled title="Exact field filters are available in search; payload and header search are unavailable.">
          <option value="indexed">Scope: Indexed Log Fields</option>
          <option value="payload">Scope: JSON Payload · Unavailable</option>
          <option value="headers">Scope: Request Headers · Unavailable</option>
          <option value="response">Scope: Receiver Response · Unavailable</option>
        </select>
        <form className="inspector-export" action={exportAction} method="get" aria-label="Export delivery records">
          {exportFields.map(field => <input type="hidden" key={field.key} name={field.key} value={filters[field.key]} />)}
          <button className="hs-inspector-export-action" type="submit" name="export_type" value="json" disabled={!exportEnabled}>Export JSON</button>
          <button className="hs-inspector-export-action" type="submit" name="export_type" value="csv" disabled={!exportEnabled}>Export CSV</button>
        </form>
      </>} secondary={<>
        <nav
          className="inspector-status-filters"
          aria-label="Filter delivery status"
        >
          {statuses.map((status) => (
            <button
              key={status || "all"}
              type="button"
              disabled={busy}
              aria-pressed={selected === status}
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
        <div className="hs-inspector-quick">
          <span>Quick:</span>
          {[["invoice.paid", "event_type"], ["429", "http_status"], ["503", "http_status"]].map(([value, key]) =>
            <button type="button" key={value} disabled={busy} onClick={() => void load({ ...filters, [key]: value }, 1)}>{value}</button>)}
          <button type="button" disabled title="Payload content search is unavailable in Live">NGN</button>
        </div>
        <span
          className="workspace-muted inspector-result-count"
          aria-live="polite"
        >
          {events
            ? events.count.toLocaleString() +
              (view === "Deliveries" ? " results" : " deliveries")
            : "Results unavailable"}
        </span>
        <button
          type="button"
          className="inspector-icon-button"
          aria-label={live ? "Pause live updates" : "Resume live updates"}
          title={live ? "Pause live updates" : "Resume live updates"}
          onClick={() => setLive(!live)}
        >
          {live ? (
            <Pause size={16} aria-hidden />
          ) : (
            <Play size={16} aria-hidden />
          )}
        </button>

      </>} />

      {busy && (
        <p className="workspace-muted" role="status">
          Updating activity…
        </p>
      )}
      {view === "Attempts" && <p className="workspace-muted text-sm">Automatic updates are paused while viewing attempts. <button type="button" className="workspace-back" disabled={busy} onClick={() => void load(filters, page, false)}>Refresh deliveries</button></p>}
      {events && refreshFailed && (
        <p className="workspace-muted" role="status">
          Showing the last available activity. {live && view === "Deliveries" ? "Live updates retry automatically." : "Refresh to try again."}
        </p>
      )}
      {!events ? (
        <div className="workspace-empty">
          <p role="alert">Delivery history is temporarily unavailable.</p>
          <button
            type="button"
            className="workspace-button workspace-button-alt"
            disabled={busy}
            onClick={() => void load(filters, page, false)}
          >
            Retry delivery logs
          </button>
        </div>
      ) : view === "Attempts" ? (
        <ActivityAttempts
          projectId={projectId}
          events={events.results}
          inspect={(id, attempt) => setInspection({ id, attempt })}
        />
      ) : events.results.length ? (
        <div className="inspector-table-scroll inspector-records-scroll">
          <table className="inspector-table inspector-record-table inspector-delivery-table" role="table" aria-label="Delivery records">
            <thead role="rowgroup">
              <tr role="row">
                <th scope="col" role="columnheader">Time (UTC)</th>
                <th scope="col" role="columnheader">Destination</th>
                <th scope="col" role="columnheader">Event</th>
                <th scope="col" role="columnheader">Status</th>
                <th scope="col" role="columnheader">Delivery time</th>
                <th scope="col" role="columnheader">Attempts</th>
              </tr>
            </thead>
            <tbody role="rowgroup">
              {events.results.map((event) => (
                <tr
                  role="row" key={event.id}
                  onClick={(click) => {
                    if (
                      !(click.target instanceof Element) ||
                      click.target.closest("a") ||
                      window.getSelection()?.toString()
                    )
                      return;
                    const link = click.currentTarget.querySelector("a");
                    link?.focus();
                    link?.click();
                  }}
                >
                  <td role="cell" data-field="time"><span className="inspector-cell-label" aria-hidden="true">Time (UTC)</span>{inspectorTime(event.created_at)}</td>
                  <td role="cell" data-field="destination"><span className="inspector-cell-label" aria-hidden="true">Destination</span>{event.destination_name}</td>
                  <td role="cell" data-field="event">
                    <Link
                      className="inspector-row-link"
                      href={baseLink + "/" + event.id}
                      aria-label={
                        "View delivery details for " +
                        event.event_type +
                        ", " +
                        event.id
                      }
                      prefetch={false}
                      onClick={(click) => {
                        if (
                          click.defaultPrevented ||
                          click.button !== 0 ||
                          click.metaKey ||
                          click.ctrlKey ||
                          click.shiftKey ||
                          click.altKey
                        )
                          return;
                        click.preventDefault();
                        setInspection({ id: event.id });
                      }}
                    >
                      {event.event_type}
                    </Link>
                  </td>
                  <td role="cell" data-field="status">
                    <span className="inspector-cell-label" aria-hidden="true">Status</span>
                    <span className={"activity-status status-" + event.status}>
                      {event.status}
                    </span>
                  </td>
                  <td role="cell" data-field="duration">
                    <span className="inspector-cell-label" aria-hidden="true">Delivery time</span>
                    {deliveryTimeLabel(event.created_at, event.delivered_at)}
                  </td>
                  <td role="cell" data-field="attempts"><span className="inspector-cell-label" aria-hidden="true">Attempts</span>{event.attempt_count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="workspace-empty">
          {hasFilters ? (
            <p>No deliveries match the selected filters.</p>
          ) : refreshFailed ? (
            <p>No deliveries in the last available results.</p>
          ) : page === 1 && events.count === 0 ? (
            <>
              <p>No deliveries yet. Send a test event to see it here.</p>
              {canStartFirstWebhook && !busy && (
                <Link href={projectLink + "#first-webhook"} className="workspace-back">
                  Set up your first webhook
                </Link>
              )}
            </>
          ) : (
            <p>No deliveries on this page.</p>
          )}
        </div>
      )}
      <footer className="inspector-list-footer">
        <div className="inspector-export">
          {canExport && events && events.count > 200 && (
            <small className="workspace-muted">
              Export limits are 200 events for JSON and 2,000 for CSV.
            </small>
          )}
        </div>
        <nav className="inspector-pager" aria-label="Event pages">
          <span className="workspace-muted">
            {view === "Attempts" ? "Delivery page" : "Page"} {page}
          </span>
          <label className="inspector-page-size">
            <select
              aria-label="Events per page"
              value={filters.page_size || "5"}
              disabled={busy}
              onChange={(event) =>
                void load({ ...filters, page_size: event.target.value }, 1)
              }
            >
              {[5, 10, 20, 50, 100].map((size) => (
                <option key={size} value={size}>
                  {size} per page
                </option>
              ))}
            </select>
            <ChevronDown size={14} aria-hidden />
          </label>
          <div className="inspector-page-arrows">
            <button
              className="inspector-icon-button"
              type="button"
              aria-label="Previous page"
              disabled={busy || page <= 1}
              onClick={() => void load(filters, page - 1)}
            >
              <ChevronLeft size={16} aria-hidden />
            </button>
            <button
              className="inspector-icon-button"
              type="button"
              aria-label="Next page"
              disabled={busy || !events?.next}
              onClick={() => void load(filters, page + 1)}
            >
              <ChevronRight size={16} aria-hidden />
            </button>
          </div>
        </nav>
      </footer>
      {inspection && (
        <DeliveryInspector
          key={inspection.id}
          projectId={projectId}
          eventId={inspection.id}
          initialAttempt={inspection.attempt}
          canReplay={canExport}
          onReplayed={(id) => setInspection({ id })}
          onClose={() => setInspection(null)}
        />
      )}
    </section>
  );
}
