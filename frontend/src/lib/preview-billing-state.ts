"use client";

import { useCallback, useEffect, useMemo, useState, type SetStateAction } from "react";

type Mode = "Testing" | "Production";
type ExampleReceipt = {
  id: string;
  date: string;
  description: string;
  reference: string;
  amount: string;
  status: string;
};
type PreviewBilling = {
  planId: string;
  flexBalance: number;
  records: ExampleReceipt[];
};

// A preview is not a billing system. Never load or persist payment history,
// plan/credit state or references from localStorage, even if the values are
// intended to be synthetic. Keep the entire simulation together in memory.
const empty: PreviewBilling = { planId: "free", flexBalance: 0, records: [] };

export function usePreviewBillingState(
  environment: string,
  examples: readonly ExampleReceipt[],
  enabled = true,
) {
  const mode: Mode = environment === "Testing" ? "Testing" : "Production";
  const initial = useMemo<PreviewBilling>(
    () => enabled && mode === "Testing"
      ? { planId: "team", flexBalance: 50000, records: examples.map(record => ({ ...record })) }
      : empty,
    [enabled, mode, examples],
  );
  const [byMode, setByMode] = useState<Partial<Record<Mode, PreviewBilling>>>({});
  const current = enabled ? byMode[mode] ?? initial : empty;

  // Reset before rendering a changed authentication boundary, rather than
  // scheduling an extra effect-driven render or reviving old preview records.
  const [previousEnabled, setPreviousEnabled] = useState(enabled);
  if (previousEnabled !== enabled) {
    setPreviousEnabled(enabled);
    if (!enabled) setByMode({});
  }

  useEffect(() => {
    // Remove the six legacy preview billing entries without inspecting any
    // stored content. Leave unrelated dashboard configuration untouched.
    try {
      for (const env of ["Testing", "Production"] as const) {
        for (const field of ["billing", "plan", "flex-balance"] as const) {
          window.localStorage.removeItem(`hookstride.dashboard.preview.v2:${env}:${field}`);
        }
      }
    } catch {
      // Storage may be disabled. The current simulation never reads or writes it.
    }
  }, []);

  const setField = useCallback(<Field extends keyof PreviewBilling>(
    field: Field,
    update: SetStateAction<PreviewBilling[Field]>,
  ) => {
    if (!enabled) return;
    setByMode(previous => {
      const selected = previous[mode] ?? initial;
      const value = typeof update === "function"
        ? (update as (value: PreviewBilling[Field]) => PreviewBilling[Field])(selected[field])
        : update;
      return { ...previous, [mode]: { ...selected, [field]: value } };
    });
  }, [enabled, initial, mode]);

  const setPlanId = useCallback((update: SetStateAction<string>) => setField("planId", update), [setField]);
  const setFlexBalance = useCallback((update: SetStateAction<number>) => setField("flexBalance", update), [setField]);
  const setRecords = useCallback((update: SetStateAction<ExampleReceipt[]>) => setField("records", update), [setField]);

  return { ...current, setPlanId, setFlexBalance, setRecords };
}
