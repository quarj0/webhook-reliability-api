"use client";
import { DashboardDate } from "../dashboard-date";
import { formatInspectorJson } from "@/lib/inspector-json-display";

import { useEffect } from "react";
import { RotateCcw, X } from "lucide-react";
import { StatusPill } from "./ui-primitives";

export interface InspectorAttempt {
  attempt: number;
  timestamp: string;
  status: number;
  durationMs: number | string;
  receiverMs?: number | string;
  note: string;
}

export interface InspectorEvent {
  id: string;
  status: string;
  eventType: string;
  destinationName: string;
  idempotencyKey: string;
  headers: Record<string, unknown>;
  responseHeaders?: Record<string, unknown>;
  signingProtocol?: string | null;
  inboundEvidence?: {source_id?:string;source_name?:string;provider?:string;message_id?:string;received_at?:string;route_count?:number}|null;
  payload: unknown;
  payloadIsRaw?: boolean;
  payloadAvailable?: boolean;
  creditHold?: { state: "held_for_credits" | "expired_for_credits"; expiresAt: string } | null;
  detailsAvailable?: boolean;
  transport?: "http"|"polling"|null;
  polling?: {position:string;consumer_groups:number;polled_groups:number;acknowledged_groups:number} | null;
  timing?: { dnsMs: number; tcpMs: number; tlsMs: number; receiverMs: number };
  attempts?: InspectorAttempt[];
}

export interface EventInspectorDrawerProps {
  selectedEvent: InspectorEvent | null;
  copiedId: string | null;
  onCopy: (text: string, id: string) => void;
  onReplay: (id: string) => void;
  canLiveReplay?: (id:string)=>boolean;
  onClose: () => void;
  live?: boolean;
}

export function EventInspectorDrawer({
  selectedEvent,
  copiedId,
  onCopy,
  onReplay,
  canLiveReplay,
  onClose,
  live = false,
}: EventInspectorDrawerProps) {
  useEffect(() => {
    if (!selectedEvent) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [selectedEvent, onClose]);

  if (!selectedEvent) return null;

  const hold = selectedEvent.creditHold;
  const timing = selectedEvent.timing || {
    dnsMs: 0,
    tcpMs: 0,
    tlsMs: 0,
    receiverMs: 0,
  };
  const attempts = selectedEvent.attempts || [];
  // Copy uses the exact retained redacted value, independent of formatting.
  const payloadText = selectedEvent.payloadIsRaw
    ? String(selectedEvent.payload ?? "")
    : JSON.stringify(selectedEvent.payload, null, 2);
  const payloadAvailable = (!live || selectedEvent.detailsAvailable !== false)
    && selectedEvent.payloadAvailable !== false && typeof payloadText === "string" && payloadText.length > 0;
  const payloadDisplay = payloadAvailable && selectedEvent.payloadIsRaw
    ? formatInspectorJson(payloadText) : payloadText;

  return (
    <div
      className="fixed inset-0 z-50 bg-black/70 backdrop-blur-xs flex justify-end"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl bg-[#0e0e11] border-l border-zinc-800 h-full flex flex-col justify-between overflow-hidden shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="p-4 border-b border-zinc-800 flex items-center justify-between">
          <div>
            <div className="flex items-center gap-2">
              <StatusPill status={selectedEvent.status} />
              <span className="font-mono text-xs text-zinc-200">
                {selectedEvent.id}
              </span>
            </div>
            <p className="text-xs text-zinc-400 mt-1">
              {selectedEvent.eventType} → {selectedEvent.destinationName}
            </p>
          </div>
          <div className="flex items-center gap-2">
            {!hold && selectedEvent.transport !== "polling" && <button
              type="button"
              disabled={live && !canLiveReplay?.(selectedEvent.id)}
              onClick={() => onReplay(selectedEvent.id)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              Replay Event
            </button>}
            <button
              type="button"
              onClick={onClose}
              className="p-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 text-zinc-400 cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {hold && <div className="mx-4 mt-4 p-3 rounded-lg border border-zinc-800 text-xs text-zinc-300 space-y-1">
          <p>{hold.state === "held_for_credits" ? "Accepted and waiting for credits. No delivery has been attempted." : "Expired without delivery or charge. The payload was removed; the receipt is kept."}</p>
          <p>{hold.state === "held_for_credits" ? "Expires" : "Expired"}: <DashboardDate value={hold.expiresAt}/></p>
        </div>}
        {selectedEvent.transport === "polling" && selectedEvent.polling && (
          <div className="m-4 p-3 rounded-lg border border-zinc-800 text-xs text-zinc-300 space-y-1">
            <p className="font-semibold text-zinc-100">Polling progress</p>
            <p>Position: {selectedEvent.polling.position}</p>
            <p>Polled by {selectedEvent.polling.polled_groups} / {selectedEvent.polling.consumer_groups} consumer groups</p>
            <p>Acknowledged by {selectedEvent.polling.acknowledged_groups} / {selectedEvent.polling.consumer_groups} consumer groups</p>
            <p className="text-zinc-500">No HTTP delivery attempt. Unacknowledged leases expire and can be claimed again.</p>
          </div>
        )}
        <div className="flex-1 overflow-y-auto p-5 space-y-5 text-xs">
          {live && selectedEvent.inboundEvidence && <div className="space-y-1">
            <h4 className="font-mono text-[11px] uppercase text-zinc-400">Inbound source and receipt</h4>
            <p>Source: {selectedEvent.inboundEvidence.source_name ?? selectedEvent.inboundEvidence.source_id ?? "Unavailable"}</p>
            {selectedEvent.inboundEvidence.provider && <p>Provider: {selectedEvent.inboundEvidence.provider}</p>}
            {selectedEvent.inboundEvidence.message_id && <p>Receipt: {selectedEvent.inboundEvidence.message_id}</p>}
            {selectedEvent.inboundEvidence.received_at && <p>Received: <DashboardDate value={selectedEvent.inboundEvidence.received_at}/></p>}
            {typeof selectedEvent.inboundEvidence.route_count==="number" && <p>Routes: {selectedEvent.inboundEvidence.route_count}</p>}
          </div>}
          {!hold && selectedEvent.transport !== "polling" && <>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
            <div className="p-2.5 rounded-lg bg-[#141418] border border-zinc-800">
              <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                {live ? "Outbound signing" : "HMAC Auth"}
              </span>
              <span className="font-mono text-emerald-400 mt-0.5 block">
                {live ? selectedEvent.signingProtocol === "standard_webhooks" ? "Standard Webhooks signed" : selectedEvent.signingProtocol === "hookstride_hmac" ? "HMAC signed" : "Not observed" : "Verified"}
              </span>
            </div>
            <div className="p-2.5 rounded-lg bg-[#141418] border border-zinc-800">
              <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                {live ? "Client DNS / TCP / TLS" : "DNS / TCP / TLS"}
              </span>
              <span className="font-mono text-zinc-200 mt-0.5 block">
                {timing.dnsMs}/{timing.tcpMs}/{timing.tlsMs}ms
              </span>
            </div>
            <div className="p-2.5 rounded-lg bg-[#141418] border border-zinc-800">
              <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                Receiver Time
              </span>
              <span className="font-mono text-zinc-200 mt-0.5 block">
                {timing.receiverMs}ms
              </span>
            </div>
            <div className="p-2.5 rounded-lg bg-[#141418] border border-zinc-800">
              <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                Idempotency
              </span>
              <span className="font-mono text-zinc-300 truncate block mt-0.5">
                {selectedEvent.idempotencyKey}
              </span>
            </div>
          </div>

          <div className="space-y-2">
            <h4 className="font-mono text-[11px] uppercase text-zinc-400">
              Delivery Attempt History
            </h4>
            <div className="space-y-2">
              {attempts.map((att) => (
                <div
                  key={att.attempt}
                  className="p-3 rounded-lg bg-[#141418] border border-zinc-800 flex items-start justify-between gap-3"
                >
                  <div>
                    <span className="font-mono font-semibold text-zinc-200">
                      Attempt #{att.attempt} • HTTP {att.status}
                    </span>
                    <p className="text-zinc-400 mt-0.5">{att.note}</p>
                  </div>
                  <span className="font-mono text-[11px] text-zinc-500 shrink-0">
                    <DashboardDate value={att.timestamp}/> · {live ? (typeof att.durationMs === "number" ? `Dispatch ${att.durationMs}ms` : typeof att.receiverMs === "number" ? `Receiver ${att.receiverMs}ms` : "Duration unavailable") : `${att.durationMs}ms`}
                  </span>
                </div>
              ))}
            </div>
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <h4 className="font-mono text-[11px] uppercase text-zinc-400">
                Outbound HTTP Headers
              </h4>
              <button
                type="button"
                onClick={() =>
                  onCopy(JSON.stringify(selectedEvent.headers, null, 2), "hdr")
                }
                className="text-[11px] font-mono text-indigo-400 hover:text-indigo-300 cursor-pointer"
              >
                {copiedId === "hdr" ? "Copied" : "Copy JSON"}
              </button>
            </div>
            <pre className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 font-mono text-[11px] text-zinc-300 overflow-x-auto">
              {live && !Object.keys(selectedEvent.headers).length ? "Headers were not retained for this attempt." : JSON.stringify(selectedEvent.headers, null, 2)}
            </pre>
          </div>

          {live && <div className="space-y-2">
            <h4 className="font-mono text-[11px] uppercase text-zinc-400">Receiver HTTP Headers</h4>
            <pre className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 font-mono text-[11px] text-zinc-300 overflow-x-auto">
              {Object.keys(selectedEvent.responseHeaders ?? {}).length ? JSON.stringify(selectedEvent.responseHeaders, null, 2) : "Safe response headers were not retained for this attempt."}
            </pre>
            <p className="text-zinc-500">Signing indicates dispatch, not receiver-side signature verification. Reused connections and proxies may not expose all client timings.</p>
          </div>}
          </>}
          {!hold && <div className="min-w-0 space-y-2">
            <div className="flex items-center justify-between">
              <h4 className="font-mono text-[11px] uppercase text-zinc-400">
                {live ? "Accepted Event JSON Payload" : "Event JSON Payload"}
              </h4>
              <button
                type="button"
                disabled={!payloadAvailable}
                onClick={() => { if (payloadAvailable) onCopy(payloadText, "pay"); }}
                className="text-[11px] font-mono text-indigo-400 hover:text-indigo-300 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {copiedId === "pay" ? "Copied" : "Copy Payload"}
              </button>
            </div>
            <pre data-testid="inspector-payload" className="w-full min-w-0 max-w-full p-3 rounded-lg bg-[#09090b] border border-zinc-800 font-mono text-[11px] text-emerald-300 whitespace-pre-wrap [overflow-wrap:anywhere]">
              {live && selectedEvent.detailsAvailable === false ? "Event detail unavailable or loading." : payloadAvailable ? payloadDisplay : "Payload unavailable."}
            </pre>
          </div>}
        </div>
      </div>
    </div>
  );
}
