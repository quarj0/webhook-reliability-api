/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { canReplay, recoverPreviewEvents } from './replay-policy';
import { useEffect, useRef, useState } from 'react';
import { isDeliveryID } from '@/lib/activity-read';
import { parseReplayReceipt, parseReplayBatch } from '@/lib/dashboard-manual-replay';


export function useDeliveryActions({
  isSandboxEnv, triggerToast, testEventType, endpoints, testPayloadJson,
  testDestId, testSimulateStatus, testSource, setEndpoints, setEvents,
  recordAccepted, setSelectedEventId, events, replayAccess,
  live, scope, activeScopeRef, activeProjectId, liveResources, liveRequest, replayIdentity,
}) {
  const replayRequests = useRef(new Map());
  const bulkRequests = useRef(new Map());
  const replayWriting = useRef(false);
  const [replayBusy,setReplayBusy] = useState(false);
  const [bulkResult,setBulkResult] = useState(null);
  const [bulkPendingState,setBulkPendingState] = useState({});
  const [hydratedScope,setHydratedScope] = useState("");
  // Only opaque request/source UUIDs, isolated to this signed-in user/workspace/project.
  // Keep uncertain requests through reload and environment switches in this browser tab.
  const durableScope = live && replayIdentity && activeProjectId
    ? "hookstride:manual-replay:v1:" + replayIdentity + ":" + scope : "";
  const bulkStorageKey = durableScope + ":bulk";
  useEffect(()=>{
    if(!durableScope)return;
    let cancelled=false;
    // The browser storage is external to React; settle hydration asynchronously
    // and ignore any stale scope that was switched before it completed.
    queueMicrotask(()=>{
      if(cancelled)return;
      try {
        const raw=sessionStorage.getItem(bulkStorageKey);
        if(raw) {
          const prior=JSON.parse(raw);
          if(!isDeliveryID(prior.key)||!Array.isArray(prior.ids)||prior.ids.length<1||prior.ids.length>25||
             new Set(prior.ids).size!==prior.ids.length||prior.ids.some(id=>!isDeliveryID(id))) return;
          bulkRequests.current.set(durableScope,prior);
          setBulkPendingState(prev=>({...prev,[durableScope]:prior}));
        }
        setHydratedScope(durableScope);
      } catch { /* Fail closed if pending writes cannot be recovered. */ }
    });
    return ()=>{cancelled=true;};
  },[durableScope,bulkStorageKey]);
  const liveReady = !!(live && durableScope && hydratedScope===durableScope && activeProjectId && !liveResources.loading &&
    liveResources.projectId === activeProjectId && liveResources.replayCapabilities?.manual_available === true);
  const pendingBulk = live ? bulkPendingState[durableScope] : undefined;
  const bulkCount = pendingBulk?.ids.length ?? Math.min(25,events.filter(ev=>ev.status === "Failed / DLQ" && isDeliveryID(ev.id)).length);
  const canLiveReplay = eventId => liveReady && !replayBusy && isDeliveryID(eventId) &&
    events.some(ev=>ev.id === eventId && ["Delivered","Failed / DLQ"].includes(ev.status));
  const canLiveBulk = liveReady && !replayBusy &&
    liveResources.replayCapabilities?.available === true && bulkCount > 0;
  const clearBulkResult = () => {
    if (replayWriting.current) return;
    try {sessionStorage.removeItem(bulkStorageKey);} catch {return;}
    bulkRequests.current.delete(durableScope);
    setBulkPendingState(prev=>{const next={...prev};delete next[durableScope];return next;});
    setBulkResult(null);
  };
  const confirmResponse = (value,key) => {
    if (!value || value.project !== activeProjectId || value.request_id !== key || !Array.isArray(value.results))
      throw Error("Replay result could not be confirmed. Retry the same request.");
  };
  // ACTION HANDLERS
  // ============================================================================
  const handleDispatchTestWebhook = (e) => {
    e?.preventDefault();
    if (!isSandboxEnv) {
      triggerToast(
        "Testing Only",
        "Switch to Testing to simulate delivery. Production has no connected data flow.",
      );
      return;
    }
    if (!testEventType.trim()) {
      triggerToast(
        "Event type required",
        "Enter the event type before dispatching.",
      );
      return;
    }
    if (endpoints.filter((ep) => ep.status !== "Paused").length === 0) {
      triggerToast(
        "No Destination Configured",
        "Register at least one destination endpoint before sending test events.",
      );
      return;
    }
    let parsedPayload = {};
    try {
      parsedPayload = JSON.parse(testPayloadJson);
    } catch {
      triggerToast(
        "Invalid JSON Payload",
        "Please fix the JSON syntax before dispatching.",
      );
      return;
    }

    const dest = endpoints.find(
      (ep) => ep.id === testDestId && ep.status !== "Paused",
    );
    if (!dest) {
      triggerToast("Destination unavailable", "Select an active destination.");
      return;
    }
    const httpCode = Number(testSimulateStatus);
    const status =
      httpCode >= 200 && httpCode < 300
        ? "Delivered"
        : httpCode === 429
          ? "Retrying"
          : "Failed / DLQ";
    const newId = `evt_01${crypto.randomUUID().replaceAll("-", "")}`;
    const latency = httpCode === 200 ? 89 : 512;

    const dispatched = {
      id: newId,
      direction: "Test Studio",
      source: testSource,
      eventType: testEventType,
      destinationId: dest.id,
      destinationName: dest.name,
      destinationUrl: dest.url,
      status,
      httpCode,
      latencyMs: latency,
      timing: { dnsMs: 3, tcpMs: 7, tlsMs: 14, receiverMs: latency - 24 },
      signatureVerified: true,
      idempotencyKey: `idem_test_${crypto.randomUUID()}`,
      timestamp: new Date().toISOString(),
      relativeTime: "just now",
      attempts: [
        {
          attempt: 1,
          timestamp: new Date().toTimeString().split(" ")[0],
          status: httpCode,
          durationMs: latency,
          note:
            httpCode === 200
              ? "Test Studio — 200 OK acknowledged by receiver"
              : dest.autoReplay?.enabled
                ? `Test Studio — Simulated HTTP ${httpCode}; queued for Auto-Replay (${dest.autoReplay.mode})`
                : `Test Studio — Simulated HTTP ${httpCode}; parked in DLQ (Manual Replay only)`,
        },
      ],
      headers: {
        "Content-Type": "application/json",
        "X-HookStride-Event-Id": newId,
        "X-HookStride-Signature":
          "t=1734288600,v1=9f8e7d6c5b4a3f2e1d0c9b8a7f6e5d4c",
        "X-HookStride-Test": "true",
      },
      payload: parsedPayload,
    };

    if (httpCode >= 500)
      setEndpoints((prev) =>
        prev.map((ep) =>
          ep.id === dest.id
            ? { ...ep, status: "Degraded", circuitState: "Open" }
            : ep,
        ),
      );
    setEvents((prev) => [dispatched, ...prev]);
    recordAccepted();
    setSelectedEventId(
      isSandboxEnv ? newId.replace("evt_01", "evt_test_") : newId,
    );
    triggerToast(
      `Test Event Dispatched (${httpCode})`,
      `Simulated ${testEventType} for ${dest.name} and opened in Event Inspector; no network delivery.`,
    );
  };

  const handleReplayEvent = async (eventId) => {
    if (live) {
      if (!canLiveReplay(eventId) || replayWriting.current) return;
      const project = activeProjectId, replayScope = scope;
      const cacheKey = durableScope + ":single:" + eventId;
      let key;
      try {
        key=sessionStorage.getItem(cacheKey) || replayRequests.current.get(cacheKey) || crypto.randomUUID();
        if(!isDeliveryID(key))throw Error("Invalid pending replay request");
        sessionStorage.setItem(cacheKey,key);
        replayRequests.current.set(cacheKey,key);
      } catch {
        triggerToast("Replay unavailable","Cannot preserve the replay request in this browser tab.");
        return;
      }
      replayWriting.current=true;setReplayBusy(true);
      try {
        const response=await liveRequest("/api/dashboard/live",{method:"POST",body:JSON.stringify({
          replay_action:"single",project_id:project,request_id:key,event_ids:[eventId],
        })});
        confirmResponse(response,key);
        const receipt=response.results.length===1 ? parseReplayReceipt(response.results[0],eventId):null;
        if(!receipt?.id || response.queued!==1) throw Error("Replay result could not be confirmed.");
        if(replayRequests.current.get(cacheKey)===key) {
          // If this removal fails, the next click safely returns the same receipt.
          try {sessionStorage.removeItem(cacheKey);replayRequests.current.delete(cacheKey);} catch {}
        }
        if(activeScopeRef.current===replayScope) {
          liveResources.refresh();
          triggerToast("Replay accepted","New event "+receipt.id+" was queued; delivery is not yet confirmed.");
        }
      } catch(e) {
        if(activeScopeRef.current===replayScope) triggerToast("Replay not confirmed",e.message+" Retry this same event to avoid duplicate charges.");
      } finally {replayWriting.current=false;setReplayBusy(false);}
      return;
    }
    if (!isSandboxEnv) {
      triggerToast(
        "Delivery unavailable",
        "No live delivery service is connected.",
      );
      return;
    }
    const event = events.find(
      (ev) =>
        ev.id === eventId || ev.id.replace("evt_01", "evt_test_") === eventId,
    );
    if (!event || !canReplay(event, endpoints)) {
      triggerToast(
        "Replay unavailable",
        "The destination must be active and healthy.",
      );
      return;
    }
    setEvents((prev) =>
      recoverPreviewEvents(prev, endpoints, "manual", Date.now(), event.id),
    );
    triggerToast("Replay simulated", "Recorded a simulated delivery attempt.");
  };

  const handleBulkReplay = async () => {
    if (live) {
      if(!canLiveBulk || replayWriting.current) return;
      const project=activeProjectId,replayScope=scope;
      const pending=bulkRequests.current.get(durableScope) ?? {key:crypto.randomUUID(),
        ids:events.filter(ev=>ev.status==="Failed / DLQ" && isDeliveryID(ev.id)).map(ev=>ev.id).slice(0,25).sort()};
      if(!pending.ids.length)return;
      try {sessionStorage.setItem(bulkStorageKey,JSON.stringify(pending));} catch {
        triggerToast("Replay unavailable","Cannot preserve the bulk replay request in this browser tab.");
        return;
      }
      bulkRequests.current.set(durableScope,pending);
      setBulkPendingState(prev=>({...prev,[durableScope]:pending}));
      replayWriting.current=true;setReplayBusy(true);
      try {
        const response=await liveRequest("/api/dashboard/live",{method:"POST",body:JSON.stringify({
          replay_action:"bulk",project_id:project,request_id:pending.key,event_ids:pending.ids,
        })});
        confirmResponse(response,pending.key);
        const receipts=parseReplayBatch(response,pending.ids);
        if(!receipts)throw Error("Replay result could not be confirmed.");
        const queued=receipts.filter(r=>r.id).length;
        if(queued===receipts.length && bulkRequests.current.get(durableScope)?.key===pending.key) {
          try {
            sessionStorage.removeItem(bulkStorageKey);
            bulkRequests.current.delete(durableScope);
            setBulkPendingState(prev=>{const next={...prev};delete next[durableScope];return next;});
          } catch {}
        }
        if(activeScopeRef.current===replayScope) {
          setBulkResult({scope:durableScope,receipts,queued});
          liveResources.refresh();
          triggerToast("Bulk replay receipt",queued+" accepted; "+(receipts.length-queued)+" not accepted or unconfirmed.");
        }
      } catch(e) {
        if(activeScopeRef.current===replayScope)triggerToast("Bulk replay not confirmed",e.message+" Retry the same request to avoid duplicate charges.");
      } finally {replayWriting.current=false;setReplayBusy(false);}
      return;
    }
    if (!replayAccess.bulk) {
      triggerToast(
        "Upgrade required",
        "Bulk replay is available on Flex and Team.",
      );
      return;
    }
    if (!isSandboxEnv) {
      triggerToast(
        "Delivery unavailable",
        "No live delivery service is connected.",
      );
      return;
    }
    setEvents((prev) =>
      recoverPreviewEvents(prev, endpoints, "bulk", Date.now()),
    );
    triggerToast(
      "Bulk replay simulated",
      "Eligible events were replayed to healthy destinations.",
    );
  };

  const handleSimulateRecovery = (epId) => {
    if (!isSandboxEnv) return;
    const recovered = endpoints.map((ep) =>
      ep.id === epId ? { ...ep, status: "Active", circuitState: "Closed" } : ep,
    );
    setEndpoints(recovered);
    if (replayAccess.automatic) {
      setEvents((prev) =>
        recoverPreviewEvents(prev, recovered, "on-recovery", Date.now(), epId),
      );
    }
    triggerToast(
      "Recovery simulated",
      "Endpoint is healthy. Eligible auto-replay events have been processed.",
    );
  };


  return {
    handleDispatchTestWebhook, handleReplayEvent, handleBulkReplay,
    handleSimulateRecovery, canLiveReplay, canLiveBulk, bulkCount,
    pendingBulkRetry: !!pendingBulk, bulkReplayReceipts: bulkResult?.scope===durableScope ? bulkResult.receipts : null,
    clearBulkResult,
  };
}
