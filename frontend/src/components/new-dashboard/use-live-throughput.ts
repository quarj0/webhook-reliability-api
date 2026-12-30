"use client";

import { useEffect, useState } from "react";
import { isThroughputWindow, throughputSeries, validateThroughput } from "@/lib/delivery-throughput";
import { liveRequest } from "./live-dashboard-api";

type Series = ReturnType<typeof throughputSeries>;
type State = { key: string; series: Series; message: string };

export function useLiveThroughput(enabled: boolean, projectId: string, window: string) {
  const key = enabled && projectId && isThroughputWindow(window) ? projectId + ":" + window : "";
  const [state, setState] = useState<State | null>(null);
  useEffect(() => {
    if (!key || !isThroughputWindow(window)) return;
    const controller = new AbortController();
    let busy = false;
    async function refresh() {
      if (controller.signal.aborted || busy || document.visibilityState === "hidden") return;
      if (!isThroughputWindow(window)) return;
      busy = true;
      try {
        const data = await liveRequest("/api/dashboard/live?" + new URLSearchParams({
          section: "throughput", project: projectId, window,
        }), { signal: controller.signal });
        if (controller.signal.aborted) return;
        const snapshot = validateThroughput(data, projectId, window);
        if (!snapshot) throw new Error("Invalid throughput response.");
        setState({ key, series: throughputSeries(snapshot), message: "" });
      } catch (error) {
        if (!controller.signal.aborted) setState({
          key, series: [],
          message: error instanceof Error && error.message === "This time range is unavailable on your current plan."
            ? error.message : "Delivery throughput unavailable for this time range.",
        });
      } finally {
        busy = false;
      }
    }
    void refresh();
    const interval = setInterval(refresh, 60_000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      controller.abort();
      clearInterval(interval);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [key, projectId, window]);
  return key && state?.key === key
    ? state : { series: [], message: "Loading delivery throughput…" };
}
