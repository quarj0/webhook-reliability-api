/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { compareSourceMetricsDescending } from '@/lib/source-inventory-metrics';

import { useEffect, useMemo, useState } from 'react';
import { relativeEventTime } from './delivery-telemetry';
import { replayEntitlements, recoverPreviewEvents } from './replay-policy';

export function useDashboardDerived({
  events, live, deadLetterQueue, liveEventDetail, activeProjectId, selectedEventId,
  logRange, logStatusFilter, logSourceFilter, logDestinationFilter, logHttpClassFilter,
  logQuery, logSearchScope, currentPlanId, endpoints, isSandboxEnv, hasProjects,
  accountDeletedScreen, setEvents, sources, sourceQuery, sourceProviderFilter,
  sourceStatusFilter, sourceSortBy, sourcePage, setSourcePage, SOURCES_PER_PAGE,
  sourcePagination, sourceLoading,
  transformInputJson, transformEnvelopeMode, transformTopicRename,
}) {
  const [now, setNow] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  // Environment-aware event stream (Testing isolates mock data)
  const envScopedEvents = useMemo(() => {
    if (!isSandboxEnv)
      return events.map((ev) => ({
        ...ev,
        relativeTime: relativeEventTime(ev.timestamp, now),
      }));
    return events.map((ev) => ({
      ...ev,
      id: ev.id.replace("evt_01", "evt_test_"),
      headers: {
        ...ev.headers,
        "X-HookStride-Event-Id": ev.id.replace("evt_01", "evt_test_"),
      },
      relativeTime: relativeEventTime(ev.timestamp, now),
    }));
  }, [events, isSandboxEnv, now]);

  // Match selectedEvent against envScopedEvents (or fallback raw events) so clicking any row always opens the drawer
  const selectedEvent = useMemo(
    () =>
      (live
        ? liveEventDetail?.project === activeProjectId &&
          liveEventDetail?.id === selectedEventId
          ? liveEventDetail.record
          : null
        : null) ||
      envScopedEvents.find((e) => e.id === selectedEventId) ||
      events.find((e) => e.id === selectedEventId) ||
      null,
    [
      envScopedEvents,
      events,
      selectedEventId,
      live,
      liveEventDetail,
      activeProjectId,
    ],
  );

  // Delivery Inspector Filtering Engine
  const filteredEvents = useMemo(() => {
    if (live) return envScopedEvents; // Production uses the authoritative retained query, not a first-page client filter.
    return envScopedEvents.filter((ev) => {
      if (logRange?.from) {
        const ms=Date.parse(ev.timestamp);
        if (!Number.isFinite(ms) || ms<Date.parse(logRange.from) || ms>=Date.parse(logRange.to)+86400000) return false;
      }
      if (logStatusFilter !== "All" && ev.status !== logStatusFilter)
        return false;
      if (logSourceFilter !== "All" && ev.source !== logSourceFilter)
        return false;
      if (
        logDestinationFilter !== "All" &&
        ev.destinationId !== logDestinationFilter
      )
        return false;
      if (
        logHttpClassFilter === "2xx" &&
        (typeof ev.httpCode !== "number" ||
          ev.httpCode < 200 ||
          ev.httpCode >= 300)
      )
        return false;
      if (logHttpClassFilter === "429" && ev.httpCode !== 429) return false;
      if (
        logHttpClassFilter === "5xx" &&
        (typeof ev.httpCode !== "number" || ev.httpCode < 500)
      )
        return false;

      if (logQuery.trim()) {
        const q = logQuery.toLowerCase();
        const idTypeBlob =
          `${ev.id} ${ev.eventType} ${ev.destinationName} ${ev.destinationUrl} ${ev.idempotencyKey}`.toLowerCase();
        const payloadBlob = JSON.stringify(ev.payload).toLowerCase();
        const headersBlob = JSON.stringify(ev.headers).toLowerCase();
        const responseBlob = ev.attempts
          .map((a) => `${a.status} ${a.note}`)
          .join(" ")
          .toLowerCase();

        if (logSearchScope === "id_type") return idTypeBlob.includes(q);
        if (logSearchScope === "payload") return payloadBlob.includes(q);
        if (logSearchScope === "headers") return headersBlob.includes(q);
        if (logSearchScope === "response") return responseBlob.includes(q);
        return (
          idTypeBlob.includes(q) ||
          payloadBlob.includes(q) ||
          headersBlob.includes(q) ||
          responseBlob.includes(q)
        );
      }
      return true;
    });
  }, [
    envScopedEvents,
    live,
    logQuery,
    logRange,
    logSearchScope,
    logStatusFilter,
    logHttpClassFilter,
    logSourceFilter,
    logDestinationFilter,
  ]);

  const dlqEvents = useMemo(
    () => live ? deadLetterQueue.events : envScopedEvents.filter(
        (e) => e.status === "Failed / DLQ" || e.status === "Retrying",
      ),
    [envScopedEvents, live, deadLetterQueue.events],
  );

  const replayAccess = replayEntitlements(currentPlanId);
  const autoReplayEnabledCount = live
    ? endpoints.filter((ep) => ep.autoReplay?.effective === true).length
    : replayAccess.automatic
      ? endpoints.filter((ep) => ep.autoReplay?.enabled).length
      : 0;
  // The preview has no network receiver. Recovery is simulated only after an
  // explicit recovery action or a scheduled sweep against an active endpoint.
  useEffect(() => {
    if (
      !isSandboxEnv ||
      !hasProjects ||
      accountDeletedScreen ||
      !replayAccess.automatic
    )
      return;
    const timer = setInterval(() => {
      setEvents((previous) =>
        recoverPreviewEvents(previous, endpoints, "scheduled", Date.now()),
      );
    }, 15000);
    return () => clearInterval(timer);
  }, [
    isSandboxEnv,
    hasProjects,
    accountDeletedScreen,
    replayAccess.automatic,
    endpoints,
    setEvents,
  ]);

  // Filtered, Sorted & Paginated Inbound Sources
  const filteredSources = useMemo(() => {
    if(live&&sourcePagination)return sources;
    const q = sourceQuery.trim().toLowerCase();
    return sources
      .filter((src) => {
        if (
          sourceProviderFilter !== "All" &&
          src.provider !== sourceProviderFilter
        )
          return false;
        if (sourceStatusFilter !== "All" && src.status !== sourceStatusFilter)
          return false;
        if (q) {
          const hay =
            `${src.name} ${src.id} ${src.provider} ${src.ingestUrl} ${src.verification}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      })
      .sort((a, b) => {
        if (sourceSortBy === "volume")
          return compareSourceMetricsDescending(a.accepted24h, b.accepted24h);
        if (sourceSortBy === "routes")
          return compareSourceMetricsDescending(a.connectedDestinations, b.connectedDestinations);
        return a.name.localeCompare(b.name);
      });
  }, [
    sources,
    sourceQuery,
    sourceProviderFilter,
    sourceStatusFilter,
    sourceSortBy, live, sourcePagination,
  ]);

  const totalSourcePages = Math.max(
    1,
    Math.ceil((live&&sourcePagination?sourcePagination.count:filteredSources.length) / SOURCES_PER_PAGE),
  );
  useEffect(() => {
    if(!sourceLoading)setSourcePage((prev) => Math.min(prev, totalSourcePages));
  }, [setSourcePage, totalSourcePages, sourceLoading]);
  const paginatedSources = useMemo(() => {
    if(live&&sourcePagination)return filteredSources;
    const safePage = Math.min(sourcePage, totalSourcePages);
    const start = (safePage - 1) * SOURCES_PER_PAGE;
    return filteredSources.slice(start, start + SOURCES_PER_PAGE);
  }, [filteredSources, sourcePage, totalSourcePages, SOURCES_PER_PAGE, live, sourcePagination]);

  const sourceProviderCounts = useMemo(() => {
    if(live&&sourcePagination&&Object.keys(sourcePagination.providerCounts??{}).length){
      const entries=Object.entries(sourcePagination.providerCounts);
      return {All:entries.reduce((sum,[,count])=>sum+count,0),...sourcePagination.providerCounts};
    }
    const counts = { All: sources.length };
    sources.forEach((s) => {
      counts[s.provider] = (counts[s.provider] || 0) + 1;
    });
    return counts;
  }, [sources, live, sourcePagination]);

  // Computed Transformation Preview
  const transformedOutputPreview = useMemo(() => {
    try {
      const parsed = JSON.parse(transformInputJson);
      if (transformEnvelopeMode === "passthrough") {
        return JSON.stringify(parsed, null, 2);
      }
      return JSON.stringify(
        {
          hookstride_schema: "2026-12",
          topic: transformTopicRename || parsed.event || "custom.event",
          account_ref: parsed?.data?.customer || "cus_unknown",
          settled_minor_units: parsed?.data?.amount_paid ?? 0,
          currency: (parsed?.data?.currency || "usd").toUpperCase(),
        },
        null,
        2,
      );
    } catch {
      return "// Invalid JSON input — fix syntax on the left to preview output";
    }
  }, [transformInputJson, transformEnvelopeMode, transformTopicRename]);


  return {
    envScopedEvents, selectedEvent, filteredEvents, dlqEvents, replayAccess,
    autoReplayEnabledCount, filteredSources, totalSourcePages, paginatedSources,
    sourceProviderCounts, transformedOutputPreview, currentTime: now,
  };
}
