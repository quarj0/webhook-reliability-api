/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { canReplay, recoverPreviewEvents } from './replay-policy';

export function useDeliveryActions({
  isSandboxEnv, triggerToast, testEventType, endpoints, testPayloadJson,
  testDestId, testSimulateStatus, testSource, setEndpoints, setEvents,
  recordAccepted, setSelectedEventId, events, replayAccess,
}) {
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

  const handleReplayEvent = (eventId) => {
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

  const handleBulkReplay = () => {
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
    handleSimulateRecovery,
  };
}
