/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { canReplay, recoverPreviewEvents } from './replay-policy';
import { useEffect, useRef, useState } from 'react';
import { isDeliveryID } from '@/lib/activity-read';
import { replayRejection, parseReplayReceipt, parseReplayBatch, canonicalPendingReplay, canonicalAcceptedReplayIDs, replayStorageScope, storePendingReplay } from '@/lib/dashboard-manual-replay';


export function useDeliveryActions({
  isSandboxEnv, triggerToast, testEventType, endpoints, testPayloadJson,
  testDestId, testSimulateStatus, testSource, setEndpoints, setEvents,
  recordAccepted, followReplay, setSelectedEventId, events, replayAccess,
  live, scope, activeScopeRef, activeProjectId, liveResources, liveRequest, replayIdentity, activeNav, deadLetterQueue,
}) {
  const replayRequests = useRef(new Map());
  const bulkRequests = useRef(new Map());
  const acceptedBulk = useRef(new Map());
  const replayWriting = useRef(false);
  const [replayBusy,setReplayBusy] = useState(false);
  const [bulkResult,setBulkResult] = useState(null);
  const [bulkPendingState,setBulkPendingState] = useState({});
  const [acceptedBulkState,setAcceptedBulkState] = useState({});
  const [guardFailureScope,setGuardFailureScope] = useState("");
  const [hydratedScope,setHydratedScope] = useState("");
  // Only opaque request/source UUIDs, isolated to this signed-in user/workspace/project.
  // Keep uncertain requests through reload and environment switches in this browser tab.
  const durableScope = live ? replayStorageScope(replayIdentity,activeProjectId,scope) : "";
  const currentDurableScope=useRef(durableScope);
  currentDurableScope.current=durableScope;
  const bulkStorageKey = durableScope + ":bulk";
  const acceptedStorageKey = durableScope + ":accepted-bulk";
  useEffect(()=>{
    if(!durableScope)return;
    let cancelled=false;
    // The browser storage is external to React; settle hydration asynchronously
    // and ignore any stale scope that was switched before it completed.
    queueMicrotask(()=>{
      if(cancelled)return;
      try {
        const acceptedRaw=sessionStorage.getItem(acceptedStorageKey);
        const accepted=acceptedRaw ? canonicalAcceptedReplayIDs(JSON.parse(acceptedRaw)) : [];
        if(!accepted)return;
        acceptedBulk.current.set(durableScope,new Set(accepted));
        setAcceptedBulkState(prev=>({...prev,[durableScope]:accepted}));
        const raw=sessionStorage.getItem(bulkStorageKey);
        if(raw) {
          const prior=canonicalPendingReplay(JSON.parse(raw));
          if(!prior)return;
          bulkRequests.current.set(durableScope,prior);
          setBulkPendingState(prev=>({...prev,[durableScope]:prior}));
        }
        setHydratedScope(durableScope);
      } catch { /* Fail closed if pending writes cannot be recovered. */ }
    });
    return ()=>{cancelled=true;};
  },[durableScope,bulkStorageKey,acceptedStorageKey]);
  const liveReady = !!(live && durableScope && hydratedScope===durableScope && activeProjectId && (activeNav==="dlq" ? deadLetterQueue.phase==="ready" : liveResources.historyPhase==="ready") &&
    liveResources.projectId === activeProjectId && liveResources.replayCapabilities?.manual_available === true);
  const pendingBulk = live ? bulkPendingState[durableScope] : undefined;
  const acceptedTrackingUnavailable=Boolean(durableScope && guardFailureScope===durableScope);
  const loadedBulk = deadLetterQueue.phase==="ready" ? deadLetterQueue.events.filter(ev=>ev.transport === "http" && ev.status === "Failed / DLQ" && isDeliveryID(ev.id)) : [];
  const protectedIDs=new Set(acceptedBulkState[durableScope]??[]);
  const acceptedBulkCount=loadedBulk.filter(ev=>protectedIDs.has(ev.id)).length;
  const eligibleBulk=loadedBulk.filter(ev=>!protectedIDs.has(ev.id));
  const bulkCount = pendingBulk?.ids.length ?? Math.min(25,eligibleBulk.length);
  const canLiveReplay = eventId => liveReady && !replayBusy && isDeliveryID(eventId) &&
    events.some(ev=>ev.id === eventId && ev.transport === "http" && ["Delivered","Failed / DLQ"].includes(ev.status));
  const canLiveBulk = activeNav==="dlq" && deadLetterQueue.phase==="ready" && liveReady && !replayBusy &&
    liveResources.replayCapabilities?.available === true && bulkCount > 0 &&
    !pendingBulk?.ids.some(id=>events.some(ev=>ev.id===id && ev.transport!=="http"));
  const clearBulkResult = () => {
    if (replayWriting.current || !durableScope || !liveReady) return;
    const pending = bulkRequests.current.get(durableScope);
    const repeat = new Set(pending?.ids ?? loadedBulk.filter(ev=>protectedIDs.has(ev.id)).map(ev=>ev.id));
    if (!repeat.size || !window.confirm(acceptedTrackingUnavailable ?
      "Clear all browser replay tracking for this project and allow another paid request? Previously accepted events may be charged again." :
      "Clear replay tracking for these deliveries and allow another paid request? Previously accepted events may be charged again.")) return;
    const kept = acceptedTrackingUnavailable ? [] : [...(acceptedBulk.current.get(durableScope)??[])].filter(id=>!repeat.has(id));
    try {
      sessionStorage.setItem(acceptedStorageKey,JSON.stringify(kept));
      if(pending)sessionStorage.removeItem(bulkStorageKey);
    } catch {return;}
    acceptedBulk.current.set(durableScope,new Set(kept));
    setGuardFailureScope(prev=>prev===durableScope?"":prev);
    setAcceptedBulkState(prev=>({...prev,[durableScope]:kept}));
    if(pending){
      bulkRequests.current.delete(durableScope);
      setBulkPendingState(prev=>{const next={...prev};delete next[durableScope];return next;});
    }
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
        const previous=sessionStorage.getItem(cacheKey) || replayRequests.current.get(cacheKey);
        if(!previous && protectedIDs.has(eventId) && !window.confirm(
          "This delivery already has an accepted replay request. Start another paid replay? This may charge again.")) return;
        key=previous || crypto.randomUUID();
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
        if(activeScopeRef.current===replayScope && currentDurableScope.current===durableScope) {
          followReplay(eventId, receipt.id);
          if (activeNav === "dlq") deadLetterQueue.refresh();
          else void liveResources.refreshEvents().catch(() => triggerToast("Refresh unavailable", "Replay accepted. Check Delivery Inspector for the new event."));
          triggerToast("Replay accepted","New event "+receipt.id+" was queued; delivery is not yet confirmed.");
        }
      } catch(e) {
        if(activeScopeRef.current===replayScope && currentDurableScope.current===durableScope) triggerToast("Replay not confirmed",e.message+" Retry this same event to avoid duplicate charges.");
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

  const handleBulkReplay = async (selection) => {
    if (live) {
      if(!canLiveBulk || replayWriting.current) return;
      const project=activeProjectId,replayScope=scope;
      const pending=bulkRequests.current.get(durableScope) ?? {key:crypto.randomUUID(),
        ids:eligibleBulk.filter(ev=>Array.isArray(selection) && selection.includes(ev.id)).map(ev=>ev.id).slice(0,25).sort()};
      if(!pending.ids.length)return;
      try {storePendingReplay(sessionStorage,bulkStorageKey,pending);} catch {
        triggerToast("Replay unavailable","Cannot preserve the bulk replay request in this browser tab.");
        return;
      }
      bulkRequests.current.set(durableScope,pending);
      setBulkPendingState(prev=>({...prev,[durableScope]:pending}));
      setBulkResult(null);
      replayWriting.current=true;setReplayBusy(true);
      try {
        const response=await liveRequest("/api/dashboard/live",{method:"POST",body:JSON.stringify({
          replay_action:"bulk",project_id:project,request_id:pending.key,event_ids:pending.ids,
        })});
        confirmResponse(response,pending.key);
        const receipts=parseReplayBatch(response,pending.ids);
        if(!receipts)throw Error("Replay result could not be confirmed.");
        const acceptedIDs=receipts.filter(r=>r.id).map(r=>r.source_id);
        const queued=acceptedIDs.length;
        const rejected=receipts.filter(row=>!row.id && replayRejection(row)).length;
        const unknown=receipts.length-queued-rejected;
        let protectedReceipt=false;
        try {
          const guarded=canonicalAcceptedReplayIDs([...new Set([...(acceptedBulk.current.get(durableScope)??[]),...acceptedIDs])]);
          if(!guarded)throw Error("Replay tracking is full.");
          sessionStorage.setItem(acceptedStorageKey,JSON.stringify(guarded));
          acceptedBulk.current.set(durableScope,new Set(guarded));
          setAcceptedBulkState(prev=>({...prev,[durableScope]:guarded}));
          protectedReceipt=true;
          setGuardFailureScope(prev=>prev===durableScope?"":prev);
        } catch {
          setGuardFailureScope(durableScope);
          // Keep the already persisted exact pending request for safe retry;
          // do not delete its idempotency key if the accepted guard could not persist.
        }
        if(protectedReceipt && unknown===0 && bulkRequests.current.get(durableScope)?.key===pending.key) {
          try {
            sessionStorage.removeItem(bulkStorageKey);
            bulkRequests.current.delete(durableScope);
            setBulkPendingState(prev=>{const next={...prev};delete next[durableScope];return next;});
          } catch {}
        }
        if(activeScopeRef.current===replayScope && currentDurableScope.current===durableScope) {
          setBulkResult({scope:durableScope,receipts,queued});
          deadLetterQueue.refresh();
          triggerToast("Bulk replay receipt",queued+" accepted, "+rejected+" rejected, "+unknown+" unconfirmed.");
        }
      } catch(e) {
        if(activeScopeRef.current===replayScope && currentDurableScope.current===durableScope)triggerToast("Bulk replay not confirmed",e.message+" Resume the same bulk replay request to avoid duplicate charges.");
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
    handleSimulateRecovery, canLiveReplay, canLiveBulk, eligibleIds:eligibleBulk.map(ev=>ev.id), bulkCount,
    pendingBulkRetry: pendingBulk ? (replayBusy ? "sending" : "pending") : null, acceptedBulkCount, acceptedTrackingUnavailable, bulkReplayReceipts: bulkResult?.scope===durableScope ? bulkResult.receipts : null,
    clearBulkResult,
  };
}
