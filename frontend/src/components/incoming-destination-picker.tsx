"use client";

import { useId, useRef, useState } from "react";
import type { Destination, PageResult } from "@/lib/types";
import { destinationPageCount, parseDestinationPage } from "@/lib/destination-pages";
import { activePickerOptions } from "@/lib/incoming-destination-picker";

export function IncomingDestinationPicker({
  projectId, initial, selected, onSelect, label, placeholder, required = false, disabled = false,
}: {
  projectId: string;
  initial: PageResult<Destination>;
  selected: Destination | undefined;
  onSelect: (destination: Destination | undefined) => void;
  label: string;
  placeholder: string;
  required?: boolean;
  disabled?: boolean;
}) {
  const id = useId();
  const [snapshot, setSnapshot] = useState(initial);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef(false);
  const options = activePickerOptions(snapshot.results, selected);
  const last = destinationPageCount(snapshot.count);
  async function browse(target: number) {
    if (disabled || pending.current || target < 1 || target > 99999) return;
    pending.current = true;
    setLoading(true);
    setError("");
    try {
      const response = await fetch("/api/projects/" + projectId + "/destinations?page=" + target, {
        cache: "no-store", signal: AbortSignal.timeout(5500),
      });
      const result = response.ok ? parseDestinationPage(await response.json(), target) : null;
      if (!result) throw new Error("unavailable");
      setSnapshot(result);
      setPage(target);
      // Refresh the chosen row if present; clear a known paused destination.
      // A selection on another page is retained; the backend revalidates it on write.
      if (selected) {
        const current = result.results.find(row => row.id === selected.id);
        if (current) onSelect(current.is_active ? current : undefined);
        else if (result.count === 0) onSelect(undefined);
      }
    } catch {
      setError("Could not load this page. Your previous selection is unchanged. Refresh the list to try again.");
    } finally {
      pending.current = false;
      setLoading(false);
    }
  }
  return (
    <div className="min-w-0">
      <label htmlFor={id} className="mb-2 block text-sm">{label}</label>
      <select id={id} className="field w-full min-w-0" required={required}
        value={selected?.id ?? ""} disabled={disabled || loading}
        onChange={e => onSelect(options.find(row => row.id === e.target.value))}>
        <option value="">{placeholder}</option>
        {options.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
      </select>
      {(snapshot.count > 50 || page > 1 || error) && (
        <div className="mt-2 flex flex-wrap items-center gap-2" aria-label={label + " pages"}>
          <span className="workspace-muted text-xs" aria-live="polite">
            Page {page} of {Math.max(page, last)} · {snapshot.count.toLocaleString()} total destinations
          </span>
          <button type="button" className="workspace-button workspace-button-alt" disabled={disabled || loading || page <= 1} onClick={() => void browse(page - 1)}>Previous</button>
          <button type="button" className="workspace-button workspace-button-alt" disabled={disabled || loading || page >= last} onClick={() => void browse(page + 1)}>Next</button>
          <button type="button" className="workspace-button workspace-button-alt" disabled={disabled || loading} onClick={() => void browse(1)}>Refresh</button>
        </div>
      )}
      {loading && <p role="status" className="workspace-muted text-xs">Loading destinations…</p>}
      {error && <p role="alert" className="workspace-muted text-sm">{error}</p>}
      {!snapshot.results.some(row => row.is_active) && <p className="workspace-muted text-sm">
        {snapshot.count === 0 ? "No destinations configured." : "No active destinations on this page."}
      </p>}
    </div>
  );
}
