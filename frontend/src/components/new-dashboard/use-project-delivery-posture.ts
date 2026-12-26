"use client";

import { useEffect, useState } from "react";
import { parseDeliverySecurityPosture, type DeliverySecurityPosture } from "@/lib/delivery-security-posture";
import { liveRequest } from "./live-dashboard-api";

type Receipt = { project: string; data: DeliverySecurityPosture | null };

export function useProjectDeliveryPosture(projectId: string | null) {
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const current = projectId && receipt?.project === projectId ? receipt : null;
  useEffect(() => {
    if (!projectId) return;
    const controller = new AbortController();
    const options = { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]) };
    liveRequest("/api/dashboard/live?section=security-posture&project=" + encodeURIComponent(projectId), options)
      .then((value: unknown) => {
        if (!controller.signal.aborted) {
          setReceipt({ project: projectId, data: parseDeliverySecurityPosture(value, projectId) });
        }
      })
      .catch(() => { if (!controller.signal.aborted) setReceipt({ project: projectId, data: null }); });
    return () => controller.abort();
  }, [projectId]);
  useEffect(() => {
    if (!current?.data?.observed_at) return;
    const timer = setTimeout(() => setReceipt(value => value === current && value.data
      ? { ...value, data: { ...value.data, observed_at: null, runtime_verification: "not_attested" } }
      : value), Math.max(0, Date.parse(current.data.observed_at) + 930_000 - Date.now()));
    return () => clearTimeout(timer);
  }, [current]);
  return { data: current?.data ?? null, loading: !!projectId && !current };
}
