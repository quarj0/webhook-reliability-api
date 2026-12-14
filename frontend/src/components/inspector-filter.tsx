"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Search } from "lucide-react";
import { exactDestinationID } from "@/lib/inspector-destination-filter";
import { inspectorFilterValueAllowed } from "@/lib/inspector-search";

export type InspectorField = {
  key: string;
  label: string;
  options?: { value: string; label: string }[];
  allowDestinationID?: boolean;
  optionHint?: string;
};

export function InspectorFilter({
  fields,
  filters,
  apply,
}: {
  fields: InspectorField[];
  filters: Record<string, string>;
  apply: (filters: Record<string, string>) => void;
}) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [draft, setDraft] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const panel = list.current;
    const option = panel?.querySelector<HTMLElement>('[aria-selected="true"]');
    if (!panel || !option) return;
    const bounds = option.getBoundingClientRect();
    const viewport = panel.getBoundingClientRect();
    if (bounds.top < viewport.top) panel.scrollTop -= viewport.top - bounds.top;
    if (bounds.bottom > viewport.bottom)
      panel.scrollTop += bounds.bottom - viewport.bottom;
  }, [open, active]);
  const colon = draft.indexOf(":");
  const field =
    colon < 0
      ? undefined
      : fields.find((f) => f.key === draft.slice(0, colon).trim());
  const value = (field ? draft.slice(colon + 1) : draft).trim();
  const choices = field
    ? (field.options ?? []).filter((o) =>
        (o.label + " " + o.value).toLowerCase().includes(value.toLowerCase()),
      )
    : fields.filter((f) =>
        (f.key + " " + f.label).toLowerCase().includes(value.toLowerCase()),
      );
  const exactID = field?.allowDestinationID ? exactDestinationID(value) : null;
  const validValue = inspectorFilterValueAllowed(field?.key ?? "q", value);
  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      const target = event.target;
      if (
        event.key !== "/" ||
        event.altKey ||
        event.ctrlKey ||
        event.metaKey ||
        (target instanceof HTMLElement &&
          target.closest(
            "input, textarea, select, [contenteditable], dialog[open]",
          ))
      )
        return;
      event.preventDefault();
      input.current?.focus();
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, []);

  function commit(key: string, text: string) {
    const next = { ...filters };
    if (text) next[key] = text;
    else delete next[key];
    apply(next);
    input.current?.focus();
    setDraft("");
    setActive(-1);
    setOpen(false);
  }
  function pick(index: number) {
    const choice = choices[index];
    if (!choice) return;
    if ("key" in choice) {
      setDraft(choice.key + ":");
      setActive(-1);
      setOpen(true);
      input.current?.focus();
    } else if (field) commit(field.key, choice.value);
  }
  return (
    <div className="inspector-filter">
      <div className="inspector-search-input">
        <Search size={16} aria-hidden />
        <input
          ref={input}
          type="search"
          value={draft}
          autoComplete="off"
          maxLength={530}
          aria-invalid={!validValue}
          placeholder="Filter deliveries, e.g. status:failed"
          onChange={(event) => {
            setDraft(event.target.value);
            setOpen(true);
            setActive(-1);
          }}
          onFocus={() => setOpen(true)}
          onClick={() => setOpen(true)}
          onBlur={() => setOpen(false)}
          role="combobox"
          aria-label="Filter deliveries"
          aria-expanded={open}
          aria-autocomplete="list"
          aria-controls={id}
          aria-activedescendant={open && active >= 0 ? id + active : undefined}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              setOpen(false);
              return;
            }
            if (e.key === "ArrowDown" || e.key === "ArrowUp") {
              e.preventDefault();
              setOpen(true);
              if (choices.length) {
                const index =
                  e.key === "ArrowDown"
                    ? (active + 1) % choices.length
                    : active <= 0
                      ? choices.length - 1
                      : active - 1;
                setActive(index);
              }
            } else if (e.key === "Enter") {
              e.preventDefault();
              if (open && active >= 0) pick(active);
              else if (field?.allowDestinationID && exactID) commit(field.key, exactID);
              else if (field?.options && choices.length === 1) pick(0);
              else if (!field?.options && !field?.allowDestinationID && value && validValue)
                commit(field?.key ?? "q", value);
            }
          }}
        />
      </div>
      {open && (
        <div className="inspector-suggestions">
          <div
            ref={list}
            id={id}
            role="listbox"
            aria-label="Filter suggestions"
            className="inspector-options"
          >
            {choices.map((choice, i) => (
              <div
                key={"key" in choice ? choice.key : choice.value}
                role="option"
                aria-selected={i === active}
                id={id + i}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => pick(i)}
              >
                {"key" in choice && <code>{choice.key}:</code>}
                {choice.label}
              </div>
            ))}
            {choices.length === 0 && (
              <div role="presentation">
                {field?.allowDestinationID
                  ? exactID ? "Press Enter to filter this destination UUID" : "No matching suggestions. Enter an exact destination UUID."
                  : field?.options ? "No matching values" : validValue ? "Press Enter to apply" : "Filter value is too long or invalid"}
              </div>
            )}
          </div>
          {field?.optionHint && <p className="workspace-muted text-sm px-2 py-1">{field.optionHint}</p>}
          <div className="inspector-filter-hints" aria-hidden>
            <span>
              <kbd>↑</kbd> <kbd>↓</kbd> Select
            </span>
            <span>
              <kbd>Enter</kbd> Apply
            </span>
            <span>
              <kbd>Esc</kbd> Close
            </span>
          </div>
        </div>
      )}
      <div className="workspace-actions">
        {fields
          .filter((f) => filters[f.key])
          .map((f) => (
            <button
              type="button"
              key={f.key}
              className="workspace-filter-link is-current"
              aria-label={"Remove " + f.label + " filter"}
              onClick={() => commit(f.key, "")}
            >
              {f.label} ·{" "}
              {f.options?.find((o) => o.value === filters[f.key])?.label ??
                filters[f.key]}{" "}
              ×
            </button>
          ))}
      </div>
    </div>
  );
}
