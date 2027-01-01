"use client";

import { Check, ChevronDown, ChevronLeft, ChevronRight, Download, RotateCcw, Search } from "lucide-react";
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { HighlightText, StatusPill } from "./ui-primitives";
import { deliveryStreamLabel, type DeliveryStreamStatus } from "./use-delivery-stream";

export interface LogEndpointOption {
  id: string;
  name: string;
}

export interface SearchableEvent {
  id: string;
  status: string;
  relativeTime: string;
  eventType: string;
  source: string;
  payload: unknown;
  payloadPreview?:string|null;
  destinationName: string;
  destinationUrl: string;
  httpCode: number;
  creditHold?: { state: "held_for_credits" | "expired_for_credits"; expiresAt: string } | null;
  latencyMs: number | string;
  attemptCount?: number;
  transport?: "http"|"polling"|null;
  polling?: {consumer_groups:number;acknowledged_groups:number} | null;
  attempts: unknown[];
}

import { InspectorRange, type DateRange } from "./inspector-range";

export interface SearchableLogsSectionProps {
  logRange: DateRange;
  setLogRange: (next:DateRange)=>void;
  logQuery: string;
  setLogQuery: (q: string) => void;
  logSearchScope: string;
  setLogSearchScope: (s: string) => void;
  logStatusFilter: string;
  setLogStatusFilter: (s: string) => void;
  logHttpClassFilter: string;
  setLogHttpClassFilter: (s: string) => void;
  logSourceFilter: string;
  setLogSourceFilter: (s: string) => void;
  logDestinationFilter: string;
  setLogDestinationFilter: (s: string) => void;
  endpoints: LogEndpointOption[];
  filteredEvents: SearchableEvent[];
  liveSearchState?: {loading?:boolean;page:number;pageSize:number;count:number|null;hasNext:boolean;hasPrevious:boolean;notice:string|null}|null;
  onLogPage?: (page:number)=>void;
  onLogPageSize?: (size:number)=>void;
  totalEventsCount: number | string;
  historyDays: number | string;
  onExportLogs: () => void;
  onSelectEvent: (id: string) => void;
  onReplayEvent: (id: string) => void;
  canLiveReplay?: (id:string)=>boolean;
  live?: boolean;
  liveStreamActive?: boolean;
  deliveryStreamStatus?: DeliveryStreamStatus;
  onToggleStream?: () => void;
}

type FilterOption = readonly [value: string, label: string];

function InspectorFilter({
  label,
  value,
  onChange,
  options,
  className,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: readonly FilterOption[];
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const openingIndex = useRef(0);
  const typeahead = useRef({ value: "", time: 0 });
  const id = useId();
  const selectedIndex = options.findIndex(([option]) => option === value);

  function show(index = Math.max(0, selectedIndex)) {
    openingIndex.current = index;
    setOpen(true);
  }

  function close() {
    setOpen(false);
    trigger.current?.focus();
  }

  useEffect(() => {
    if (!open) return;
    list.current?.querySelectorAll("button")[openingIndex.current]?.focus();
    function dismissOutside(event: PointerEvent) {
      if (event.target instanceof Node && !root.current?.contains(event.target)) {
        setOpen(false);
      }
    }
    document.addEventListener("pointerdown", dismissOutside);
    return () => document.removeEventListener("pointerdown", dismissOutside);
  }, [open]);

  function handleListKey(event: KeyboardEvent<HTMLDivElement>) {
    const buttons = Array.from(list.current?.querySelectorAll("button") ?? []);
    const index = buttons.findIndex((button) => button === document.activeElement);
    let next: number;
    switch (event.key) {
      case "Escape":
        event.preventDefault();
        event.stopPropagation();
        close();
        return;
      case "ArrowDown":
        next = Math.min(buttons.length - 1, index + 1);
        break;
      case "ArrowUp":
        next = Math.max(0, index - 1);
        break;
      case "Home":
        next = 0;
        break;
      case "End":
        next = buttons.length - 1;
        break;
      default: {
        if (event.key.length !== 1 || event.key === " " || event.ctrlKey || event.metaKey || event.altKey) return;
        const time = Date.now();
        const key = event.key.toLocaleLowerCase();
        const previous = typeahead.current;
        const prefix = time - previous.time < 600 ? previous.value + key : key;
        typeahead.current = { value: prefix, time };
        const start = prefix.length === 1 ? index + 1 : Math.max(0, index);
        next = options.findIndex((_, offset) =>
          options[(start + offset) % options.length][1].toLocaleLowerCase().startsWith(prefix),
        );
        if (next < 0) return;
        next = (start + next) % options.length;
      }
    }
    event.preventDefault();
    buttons[next]?.focus();
  }

  return (
    <div
      ref={root}
      className={`relative max-w-full min-w-0 ${className ?? ""}`}
      onBlur={(event) => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
    >
      <button
        ref={trigger}
        type="button"
        aria-label={label}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => open ? close() : show()}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            show(selectedIndex >= 0 ? selectedIndex : event.key === "ArrowUp" ? options.length - 1 : 0);
          } else if (open && event.key === "Escape") {
            event.stopPropagation();
            close();
          }
        }}
        className="flex w-full items-center justify-between gap-2 rounded-lg border border-zinc-800 bg-[#09090b] px-2.5 py-1.5 text-left text-xs text-zinc-300 cursor-pointer focus-visible:outline-2 focus-visible:outline-indigo-400"
      >
        <span className="truncate" title={options[selectedIndex]?.[1]}>{options[selectedIndex]?.[1] ?? label}</span>
        <ChevronDown aria-hidden="true" className="size-3 shrink-0" />
      </button>
      {open && (
        <div
          ref={list}
          id={id}
          role="listbox"
          aria-label={label}
          onKeyDown={handleListKey}
          className="absolute z-20 mt-0.5 max-h-[9.625rem] w-full overflow-y-auto overscroll-contain rounded-lg border border-zinc-700 bg-[#18181b] p-1 shadow-lg"
        >
          {options.map(([option, name]) => (
            <button
              key={option}
              type="button"
              role="option"
              aria-selected={option === value}
              tabIndex={-1}
              onClick={() => {
                onChange(option);
                close();
              }}
              className="flex w-full cursor-pointer items-center justify-between gap-1 rounded px-1.5 py-1 text-left text-xs text-zinc-200 hover:bg-zinc-700 focus:bg-zinc-700 focus:outline-none aria-selected:text-indigo-200"
            >
              <span className="min-w-0 break-words">{name}</span>
              {option === value && <Check aria-hidden="true" className="size-3 shrink-0" />}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export function SearchableLogsSection({
  logRange, setLogRange,
  logQuery,
  setLogQuery,
  logSearchScope,
  setLogSearchScope,
  logStatusFilter,
  setLogStatusFilter,
  logHttpClassFilter,
  setLogHttpClassFilter,
  logSourceFilter,
  setLogSourceFilter,
  logDestinationFilter,
  setLogDestinationFilter,
  endpoints,
  filteredEvents,
  liveSearchState,
  onLogPage,
  onLogPageSize,
  totalEventsCount,
  historyDays,
  onExportLogs,
  onSelectEvent,
  onReplayEvent,
  canLiveReplay,
  live = false,
  liveStreamActive = true,
  deliveryStreamStatus,
  onToggleStream,
}: SearchableLogsSectionProps) {
  return (
    <div className="space-y-4">
      <div className="@container rounded-xl border border-zinc-800/90 bg-[#111113] p-4">
        <div className="grid items-start gap-x-2.5 gap-y-3 @min-[590px]:grid-cols-[minmax(0,1fr)_13.25rem_auto]">
          <div className="relative min-w-0">
            <Search className="absolute left-3.5 top-2.5 size-4 text-zinc-500" />
            <input
              type="text"
              value={logQuery}
              onChange={(e) => setLogQuery(e.target.value)}
              placeholder={live ? "Search event IDs, types, destination, idempotency or HTTP status…" : "Query event IDs (evt_...), payload JSON values (cus_R92mK01x, USD), headers, or receiver errors..."}
              className="w-full bg-[#09090b] border border-zinc-800 rounded-lg pl-10 pr-20 py-2 text-xs text-zinc-100 placeholder:text-zinc-500 focus:outline-none focus:border-indigo-500/70 font-mono"
            />
            {logQuery && (
              <button
                onClick={() => setLogQuery("")}
                className="absolute right-2.5 top-2 text-[11px] font-mono text-zinc-400 hover:text-zinc-200 px-1.5 py-0.5 rounded bg-zinc-900 cursor-pointer"
              >
                Clear
              </button>
            )}
          </div>

          <InspectorFilter
            label="Search scope"
            value={logSearchScope}
            onChange={setLogSearchScope}
            options={live ? [
              ["all", "Scope: Metadata & HTTP"],
              ["response", "Scope: Exact HTTP Status"],
            ] : [
              ["all", "Scope: All Log Fields"],
              ["id_type", "Scope: Event ID & Type"],
              ["payload", "Scope: JSON Payload"],
              ["headers", "Scope: Request Headers"],
              ["response", "Scope: Receiver Response"],
            ]}
            className="[&>button]:py-2"
          />

          <button
            disabled={live && (!liveSearchState || !!liveSearchState.notice || liveSearchState.loading)}
            onClick={onExportLogs}
            className="inline-flex items-center justify-center gap-1.5 px-3.5 py-2 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700/80 text-xs font-medium text-zinc-200 cursor-pointer whitespace-nowrap"
          >
            <Download className="w-3.5 h-3.5 text-zinc-400" />
            Export JSON
          </button>

          <div className="flex min-w-0 flex-wrap items-center gap-2 @min-[590px]:col-span-3 @min-[970px]:col-span-1">
            <InspectorFilter
              label="Delivery status"
              value={logStatusFilter}
              onChange={setLogStatusFilter}
              options={[
                ["All", "Status: All"],
                ["Delivered", "Delivered"],
                ...(live ? [["Pending","Pending"],["Delivering","Delivering"]] as [string,string][] : [["Retrying","Retrying"]] as [string,string][]),
                ["Failed / DLQ", "Failed / DLQ"],
                ...(live ? [["Held for credits", "Held for credits"], ["Expired awaiting credits", "Expired awaiting credits"]] as [string,string][] : []),
              ]}
              className="w-[7.5rem]"
            />
            <InspectorFilter
              label="HTTP status"
              value={logHttpClassFilter}
              onChange={setLogHttpClassFilter}
              options={[
                ["All", "HTTP: All Codes"],
                ["2xx", "2xx Success"],
                ["429", "429 Throttled"],
                ["5xx", "5xx Receiver Error"],
              ]}
              className="w-[9.875rem]"
            />
            <InspectorFilter
              label="Source"
              value={logSourceFilter}
              onChange={setLogSourceFilter}
              options={[
                ["All", "Source: All"],
                ...(live ? [["incoming","Incoming"],["api","Direct API"],["replay","Replay"]] as [string,string][] : [["Stripe","Stripe"],["Paystack","Paystack"],["Resend","Resend"],["GitHub","GitHub"],["Internal","Internal"]] as [string,string][]),
              ]}
              className="w-[6.75rem]"
            />
            <InspectorFilter
              label="Destination"
              value={logDestinationFilter}
              onChange={setLogDestinationFilter}
              options={[["All", "Destination: All"], ...endpoints.map((ep) => [ep.id, ep.name] as const)]}
              className="w-[14.25rem] @min-[970px]:w-auto @min-[970px]:max-w-[14.25rem] @min-[970px]:flex-[1_1_9rem]"
            />
          </div>

          <div className="flex min-w-0 flex-wrap items-center gap-1.5 self-center text-[11px] @min-[590px]:col-span-2 @min-[590px]:col-start-2 @min-[970px]:row-start-2">
            <span className="font-mono text-zinc-500">Quick:</span>
            {(live ? ["invoice.paid","200","429","503"] : ["invoice.paid","200","429","503","USD"]).map((chip) => (
              <button
                key={chip}
                onClick={() => {
                  if (live) {
                    setLogSearchScope(/^\d{3}$/.test(chip) ? "response" : "all");
                    setLogHttpClassFilter("All");
                  }
                  setLogQuery(chip);
                }}
                className="px-2 py-0.5 rounded bg-zinc-900 hover:bg-zinc-800 border border-zinc-800 font-mono text-zinc-300 cursor-pointer"
              >
                {chip}
              </button>
            ))}
          </div>
        </div>
        <div className="mt-3"><InspectorRange key={logRange.preset+logRange.from+logRange.to} range={logRange} change={setLogRange} days={Number(historyDays)}/></div>
        {live && <p className="mt-2 text-[11px] text-zinc-500">Search retained metadata and HTTP attempts. Open events to inspect redacted payload and headers; raw-content search is unavailable.</p>}
      </div>

      {liveSearchState?.notice && <p role="status" className="text-xs text-zinc-400">{liveSearchState.notice}</p>}
      <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
        <div className="px-4 py-2.5 border-b border-zinc-800/90 bg-[#0c0c0e] flex items-center justify-between text-xs text-zinc-400">
          <span>
            Showing{" "}
            <strong className="text-zinc-100 font-mono">
              {filteredEvents.length}
            </strong>{" "}
            of <span className="font-mono">{totalEventsCount}</span> indexed
            events ({historyDays}-day retention)
          </span>
          <div className="flex flex-wrap items-center gap-2">
            {live && deliveryStreamStatus && <span role="status" className="text-[11px] text-zinc-400">{deliveryStreamLabel(deliveryStreamStatus)}</span>}
            {live && onToggleStream && <button type="button" aria-pressed={liveStreamActive} onClick={onToggleStream} className="px-2.5 py-1 rounded bg-zinc-900 hover:bg-zinc-800 border border-zinc-800 text-[11px] font-mono text-zinc-300">{liveStreamActive ? "Pause" : "Resume"}</button>}
            <span className="font-mono text-[11px] text-zinc-500">Click any row to inspect payload & attempts</span>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500">
                <th className="py-2.5 px-4">Delivery State</th>
                <th className="py-2.5 px-4">Event & Payload Preview</th>
                <th className="py-2.5 px-4">Destination</th>
                <th className="py-2.5 px-4">HTTP / Receiver time</th>
                <th className="py-2.5 px-4 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/70 text-xs">
              {filteredEvents.map((ev) => {
                const snippet = ev.creditHold?.state === "expired_for_credits" ? "Payload removed" :
                  ev.creditHold ? "Payload not shown while held" :
                  live ? (ev.payloadPreview ?? "Open event to view payload") : JSON.stringify(ev.payload);
                return (
                  <tr
                    key={ev.id}
                    onClick={() => onSelectEvent(ev.id)}
                    className="hover:bg-zinc-900/60 transition-colors cursor-pointer"
                  >
                    <td className="py-3 px-4 align-top">
                      <StatusPill status={ev.status} />
                      <div className="text-[10px] font-mono text-zinc-500 mt-1">
                        {ev.relativeTime}
                      </div>
                    </td>
                    <td className="py-3 px-4 max-w-md">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="font-mono font-medium text-zinc-100">
                          <HighlightText text={ev.id} query={logQuery} />
                        </span>
                        <span className="px-1.5 py-0.5 rounded bg-indigo-500/12 text-indigo-300 font-mono text-[11px]">
                          <HighlightText text={ev.eventType} query={logQuery} />
                        </span>
                        <span className="text-[11px] text-zinc-500">
                          via {ev.source}
                        </span>
                      </div>
                      <div className="mt-1 font-mono text-[11px] text-zinc-400 truncate bg-[#09090b] px-2 py-1 rounded border border-zinc-800/80">
                        <HighlightText text={snippet} query={logQuery} />
                      </div>
                    </td>
                    <td className="py-3 px-4 align-top">
                      <div className="text-zinc-200 font-medium">
                        <HighlightText
                          text={ev.destinationName}
                          query={logQuery}
                        />
                      </div>
                      <div className="font-mono text-[11px] text-zinc-500 truncate max-w-55">
                        <HighlightText
                          text={ev.destinationUrl}
                          query={logQuery}
                        />
                      </div>
                    </td>
                    <td className="py-3 px-4 align-top font-mono">
                      {ev.creditHold ? <span className="text-zinc-400 text-xs">Not attempted</span> : ev.transport === "polling" ? <span className="text-zinc-400 text-xs">
                        {ev.polling?.acknowledged_groups ?? "—"} / {ev.polling?.consumer_groups ?? "—"} groups acknowledged
                      </span> : <>
                      <span
                        className={
                          ev.httpCode >= 200 && ev.httpCode < 300
                            ? "text-emerald-400"
                            : ev.httpCode === 429
                              ? "text-amber-300"
                              : "text-rose-400"
                        }
                      >
                        HTTP {ev.httpCode}
                      </span>
                      <div className="text-[11px] text-zinc-500 mt-0.5">
                        {typeof ev.latencyMs === "number"
                          ? `${ev.latencyMs}ms`
                          : ev.latencyMs}{" "}
                        • {live ? (ev.attemptCount ?? "—") : ev.attempts.length}{" "}
                        att
                      </div></>}
                    </td>
                    <td className="py-3 px-4 align-top text-right">
                      {!ev.creditHold && ev.transport !== "polling" && <button
                        disabled={live && !canLiveReplay?.(ev.id)}
                        onClick={(e) => {
                          e.stopPropagation();
                          if (!live || canLiveReplay?.(ev.id)) onReplayEvent(ev.id);
                        }}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-[11px] text-zinc-200 cursor-pointer"
                      >
                        <RotateCcw className="w-3 h-3 text-indigo-400" />
                        Replay
                      </button>}
                    </td>
                  </tr>
                );
              })}
              {filteredEvents.length === 0 && !liveSearchState?.notice && (
                <tr>
                  <td colSpan={5} className="py-12 text-center text-zinc-500">
                    {liveSearchState?.loading
                      ? <div role="status" aria-label="Loading deliveries" className="h-5 rounded bg-zinc-800 motion-safe:animate-pulse"/>
                      : live && liveSearchState?.count===null ? "Delivery history unavailable." : "No log entries match your current query and facet filters."}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        {live && liveSearchState && onLogPage && onLogPageSize && (
          <nav aria-label="Delivery history pagination" className="flex flex-wrap items-center justify-end gap-2 border-t border-zinc-800 px-4 py-3 text-xs text-zinc-400">
            <label className="flex items-center gap-2">
              Rows per page
              <select
                aria-label="Rows per page"
                value={liveSearchState.pageSize}
                onChange={(event)=>onLogPageSize(Number(event.target.value))}
                className="rounded-md border border-zinc-700 bg-zinc-900 px-2 py-1.5 text-zinc-200 focus-visible:outline-2 focus-visible:outline-indigo-400"
              >
                {[5,10,20,50,100].map(size=><option key={size} value={size}>{size}</option>)}
              </select>
            </label>
            <span className="px-1">Page {liveSearchState.page}</span>
            <button type="button" aria-label="Previous history page"
              disabled={!liveSearchState.hasPrevious || !!liveSearchState.notice}
              onClick={()=>onLogPage(liveSearchState.page-1)}
              className="rounded-md border border-zinc-700 bg-zinc-900 p-1.5 text-zinc-200 hover:bg-zinc-800 disabled:opacity-40 disabled:hover:bg-zinc-900">
              <ChevronLeft aria-hidden="true" className="size-4" />
            </button>
            <button type="button" aria-label="Next history page"
              disabled={!liveSearchState.hasNext || !!liveSearchState.notice}
              onClick={()=>onLogPage(liveSearchState.page+1)}
              className="rounded-md border border-zinc-700 bg-zinc-900 p-1.5 text-zinc-200 hover:bg-zinc-800 disabled:opacity-40 disabled:hover:bg-zinc-900">
              <ChevronRight aria-hidden="true" className="size-4" />
            </button>
          </nav>
        )}
      </div>
    </div>
  );
}
