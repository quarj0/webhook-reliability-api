"use client";

import { Download, RotateCcw, Search } from "lucide-react";
import { HighlightText, StatusPill } from "./ui-primitives";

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
  destinationName: string;
  destinationUrl: string;
  httpCode: number;
  latencyMs: number | string;
  attemptCount?: number;
  attempts: unknown[];
}

export interface SearchableLogsSectionProps {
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
  totalEventsCount: number | string;
  historyDays: number | string;
  onExportLogs: () => void;
  onSelectEvent: (id: string) => void;
  onReplayEvent: (id: string) => void;
  live?: boolean;
}

export function SearchableLogsSection({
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
  totalEventsCount,
  historyDays,
  onExportLogs,
  onSelectEvent,
  onReplayEvent,
  live = false,
}: SearchableLogsSectionProps) {
  return (
    <div className="space-y-4">
      <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3">
        <div className="flex flex-col md:flex-row gap-2.5">
          <div className="relative flex-1">
            <Search className="w-4 h-4 text-zinc-500 absolute left-3.5 top-2.5" />
            <input
              type="text"
              value={logQuery}
              onChange={(e) => setLogQuery(e.target.value)}
              placeholder="Query event IDs (evt_...), payload JSON values (cus_R92mK01x, NGN), headers, or receiver errors..."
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

          <select
            value={logSearchScope}
            onChange={(e) => setLogSearchScope(e.target.value)}
            className="bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-xs text-zinc-200 focus:outline-none focus:border-indigo-500/70 cursor-pointer"
          >
            <option value="all">Scope: All Log Fields</option>
            <option value="id_type">Scope: Event ID & Type</option>
            <option value="payload">Scope: JSON Payload</option>
            <option value="headers">Scope: Request Headers</option>
            <option value="response">Scope: Receiver Response</option>
          </select>

          <button
            disabled={live}
            onClick={onExportLogs}
            className="inline-flex items-center justify-center gap-1.5 px-3.5 py-2 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700/80 text-xs font-medium text-zinc-200 cursor-pointer"
          >
            <Download className="w-3.5 h-3.5 text-zinc-400" />
            Export JSON
          </button>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={logStatusFilter}
              onChange={(e) => setLogStatusFilter(e.target.value)}
              className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-1.5 text-xs text-zinc-300 cursor-pointer"
            >
              <option value="All">Status: All</option>
              <option value="Delivered">Delivered</option>
              <option value="Retrying">Retrying</option>
              <option value="Failed / DLQ">Failed / DLQ</option>
            </select>

            <select
              value={logHttpClassFilter}
              onChange={(e) => setLogHttpClassFilter(e.target.value)}
              className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-1.5 text-xs text-zinc-300 cursor-pointer"
            >
              <option value="All">HTTP: All Codes</option>
              <option value="2xx">2xx Success</option>
              <option value="429">429 Throttled</option>
              <option value="5xx">5xx Receiver Error</option>
            </select>

            <select
              value={logSourceFilter}
              onChange={(e) => setLogSourceFilter(e.target.value)}
              className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-1.5 text-xs text-zinc-300 cursor-pointer"
            >
              <option value="All">Source: All</option>
              <option value="Stripe">Stripe</option>
              <option value="Paystack">Paystack</option>
              <option value="Resend">Resend</option>
              <option value="GitHub">GitHub</option>
              <option value="Internal">Internal</option>
            </select>

            <select
              value={logDestinationFilter}
              onChange={(e) => setLogDestinationFilter(e.target.value)}
              className="bg-[#09090b] border border-zinc-800 rounded-lg px-2.5 py-1.5 text-xs text-zinc-300 cursor-pointer"
            >
              <option value="All">Destination: All</option>
              {endpoints.map((ep) => (
                <option key={ep.id} value={ep.id}>
                  {ep.name}
                </option>
              ))}
            </select>
          </div>

          <div className="flex items-center gap-1.5 text-[11px]">
            <span className="text-zinc-500 font-mono">Quick:</span>
            {["invoice.paid", "429", "503", "NGN"].map((chip) => (
              <button
                key={chip}
                onClick={() => setLogQuery(chip)}
                className="px-2 py-0.5 rounded bg-zinc-900 hover:bg-zinc-800 border border-zinc-800 font-mono text-zinc-300 cursor-pointer"
              >
                {chip}
              </button>
            ))}
          </div>
        </div>
      </div>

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
          <span className="font-mono text-[11px] text-zinc-500">
            Click any row to inspect payload & attempts
          </span>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500">
                <th className="py-2.5 px-4">Delivery State</th>
                <th className="py-2.5 px-4">Event & Payload Preview</th>
                <th className="py-2.5 px-4">Destination</th>
                <th className="py-2.5 px-4">HTTP / Latency</th>
                <th className="py-2.5 px-4 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/70 text-xs">
              {filteredEvents.map((ev) => {
                const snippet = JSON.stringify(ev.payload);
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
                      </div>
                    </td>
                    <td className="py-3 px-4 align-top text-right">
                      <button
                        disabled={live}
                        onClick={(e) => {
                          e.stopPropagation();
                          if (!live) onReplayEvent(ev.id);
                        }}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-[11px] text-zinc-200 cursor-pointer"
                      >
                        <RotateCcw className="w-3 h-3 text-indigo-400" />
                        Replay
                      </button>
                    </td>
                  </tr>
                );
              })}
              {filteredEvents.length === 0 && (
                <tr>
                  <td colSpan={5} className="py-12 text-center text-zinc-500">
                    No log entries match your current query and facet filters.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
