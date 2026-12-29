/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { useRef, useState } from 'react';
import { generatePreviewSigningSecret } from './use-preview-state';
import { recoverPreviewEvents } from './replay-policy';

export function useDestinationActions({
  live, activeProjectId, scope, activeScopeRef, liveResources, liveRequest,
  endpoints, isSandboxEnv, replayAccess, setEndpoints, setEvents, triggerToast,
  setLiveSecrets, setRevealedSecrets, newDestName, newDestUrl, currentPlan,
  setShowAddDestModal, setNewDestName, setNewDestUrl,
  newDestAutoReplayEnabled, newDestAutoReplayMode, newDestAutoReplayMaxAttempts,
}) {
  const [liveDestinationBusy, setLiveDestinationBusy] = useState(false);
  const destinationWriteRef = useRef(false);
  const canDestination = (action) =>
    !live ||
    (!liveDestinationBusy &&
      liveResources.destinationPhase === "ready" &&
      liveResources.destinationCapabilities?.[action] === true);
  async function mutateDestination(action, payload) {
    if (!live || destinationWriteRef.current || !activeProjectId)
      throw Error("Operation unavailable.");
    destinationWriteRef.current = true;
    setLiveDestinationBusy(true);
    try {
      const result = await liveRequest("/api/dashboard/live", {
        method: "POST",
        body: JSON.stringify({
          destination_action: action,
          project_id: activeProjectId,
          ...payload,
        }),
      });
      if (activeScopeRef.current !== scope)
        throw Error(
          "Project selection changed. The backend accepted the operation.",
        );
      if (action === "auto_replay") {
        const saved = result?.destination;
        if (saved?.id !== payload.destination_id || saved.auto_replay_enabled !== payload.auto_replay_enabled) {
          liveResources.refresh();
          throw Error("Could not confirm the saved replay setting.");
        }
        liveResources.applyReplay(saved);
      } else liveResources.refresh();
      return result;
    } finally {
      destinationWriteRef.current = false;
      setLiveDestinationBusy(false);
    }
  }
  const handleToggleEndpoint = async (epId) => {
    const endpoint = endpoints.find((ep) => ep.id === epId);
    if (!endpoint) return;
    const nextStatus = endpoint.status === "Paused" ? "Active" : "Paused";
    if (live) {
      if (!canDestination("edit")) return;
      try {
        await mutateDestination("status", {
          destination_id: epId,
          is_active: nextStatus === "Active",
        });
        triggerToast("Destination " + nextStatus, "Destination updated.");
      } catch (e) {
        triggerToast("Update failed", e.message);
      }
      return;
    }
    const nextEndpoints = endpoints.map((ep) =>
      ep.id === epId
        ? {
            ...ep,
            status: nextStatus,
            circuitState: nextStatus === "Active" ? "Closed" : "Open",
          }
        : ep,
    );
    setEndpoints(nextEndpoints);
    if (isSandboxEnv && nextStatus === "Active" && replayAccess.automatic)
      setEvents((prev) =>
        recoverPreviewEvents(
          prev,
          nextEndpoints,
          "on-recovery",
          Date.now(),
          epId,
        ),
      );
    triggerToast(
      `Destination ${nextStatus}`,
      `${endpoint.name} is now ${nextStatus.toLowerCase()} for new deliveries.`,
    );
  };

  const handleUpdateEndpointAutoReplay = async (epId, patch) => {
    if (live) {
      const ep = endpoints.find((x) => x.id === epId);
      if (!canDestination("edit") || !ep?.autoReplayAvailable) return;
      const fields = Object.keys(patch);
      if (fields.length >= 1 && fields.length <= 2 && fields.every(field => field === "mode" || field === "maxAttempts")) {
        const policy = ep.autoReplay;
        if (!policy?.configurable || destinationWriteRef.current || !activeProjectId) return;
        const mode = patch.mode ?? policy.mode;
        const cap = patch.maxAttempts ?? policy.maxAttempts;
        if (!policy.availableModes.includes(mode) || !Number.isSafeInteger(cap) ||
            cap < 1 || cap > policy.planMaxAttempts) {
          triggerToast("Invalid recovery policy", "Choose the permitted trigger and replay cap.");
          return;
        }
        destinationWriteRef.current = true;
        setLiveDestinationBusy(true);
        try {
          const saved = await liveRequest("/api/dashboard/live", {method:"POST", body:JSON.stringify({
            recovery_action:"configure",project_id:activeProjectId,destination_id:epId,
            trigger:mode === "scheduled" ? "scheduled_sweeps" : "successful_delivery",
            max_replays_per_event:cap,
          })});
          if (activeScopeRef.current !== scope) throw Error("Project selection changed. The backend accepted the operation.");
          liveResources.applyReplay({id:epId, auto_replay_enabled:true}, saved);
          triggerToast("Auto-Replay policy saved", "Effective after runtime confirmation.");
        } catch (e) { triggerToast("Update failed", e.message); }
        finally { destinationWriteRef.current=false; setLiveDestinationBusy(false); }
        return;
      }
      if (fields.join(",") !== "enabled") return;
      try {
        await mutateDestination("auto_replay", {
          destination_id: epId,
          auto_replay_enabled: patch.enabled,
        });
        triggerToast("Auto-Replay saved", patch.enabled ? "Waiting for delivery service confirmation." : "Automatic replay is off.");
      } catch (e) {
        triggerToast("Update failed", e.message);
      }
      return;
    }
    if (!replayAccess.automatic) {
      triggerToast(
        "Upgrade required",
        "Automatic replay is available on Flex and Team.",
      );
      return;
    }
    setEndpoints((prev) =>
      prev.map((ep) => {
        if (ep.id !== epId) return ep;
        const nextAuto = {
          enabled: true,
          mode: "on-recovery",
          maxAttempts: 5,
          windowHours: 24,
          ...(ep.autoReplay || {}),
          ...patch,
        };
        return { ...ep, autoReplay: nextAuto };
      }),
    );
  };

  const handleRotateEndpointSecret = async (epId) => {
    if (live) {
      if (!canDestination("rotate")) return;
      try {
        const result = await mutateDestination("rotate", {
          destination_id: epId,
        });
        if (typeof result?.signing_secret === "string") {
          setLiveSecrets((prev) => ({
            ...prev,
            [activeProjectId]: {
              ...prev[activeProjectId],
              [epId]: result.signing_secret,
            },
          }));
          setRevealedSecrets((prev) => ({ ...prev, [epId]: true }));
        }
      } catch (e) {
        triggerToast("Rotation failed", e.message);
      }
      return;
    }
    const freshSecret = generatePreviewSigningSecret();
    setEndpoints((prev) =>
      prev.map((ep) => (ep.id === epId ? { ...ep, secret: freshSecret } : ep)),
    );
    setRevealedSecrets((prev) => ({ ...prev, [epId]: true }));
    triggerToast(
      "Signing Secret Rotated",
      "New local signing credential generated.",
    );
  };

  const handleCreateDestination = async (e) => {
    e.preventDefault();
    const method = new FormData(e.currentTarget).get("delivery-method");
    if (method === "polling") {
      if (!live || !canDestination("pollingCreate") || !newDestName.trim()) return;
      try {
        await mutateDestination("create", {name:newDestName.trim(),transport:"polling"});
        setNewDestName("");
        setNewDestUrl("");
        setShowAddDestModal(false);
        triggerToast("Polling Stream Registered", "Consumer management becomes available after stream configuration is published.");
      } catch (error) {
        triggerToast("Destination creation failed", error.message);
      }
      return;
    }
    if (!newDestName.trim() || !newDestUrl.trim()) return;
    try {
      const url = new URL(newDestUrl.trim());
      if (url.protocol !== "https:" || url.username || url.password)
        throw Error();
    } catch {
      triggerToast(
        "Invalid receiver URL",
        "Enter an HTTPS URL without embedded credentials.",
      );
      return;
    }
    if (live) {
      if (!canDestination("create")) return;
      const standard = new FormData(e.currentTarget).get("signing_protocol") === "standard_webhooks";
      if (standard && !canDestination("standardWebhooks")) return;
      try {
        const result = await mutateDestination("create", {
          name: newDestName.trim(),
          url: newDestUrl.trim(),
          ...(standard ? { signing_protocol: "standard_webhooks" } : {}),
        });
        if (
          typeof result?.signing_secret === "string" &&
          result.destination?.id
        ) {
          setLiveSecrets((prev) => ({
            ...prev,
            [activeProjectId]: {
              ...prev[activeProjectId],
              [result.destination.id]: result.signing_secret,
            },
          }));
          setRevealedSecrets((prev) => ({
            ...prev,
            [result.destination.id]: true,
          }));
        }
        setNewDestName("");
        setNewDestUrl("");
        setShowAddDestModal(false);
        triggerToast("Destination Registered", "Destination created.");
      } catch (e) {
        triggerToast("Destination creation failed", e.message);
      }
      return;
    }
    if (endpoints.length >= currentPlan.destinationLimit) {
      triggerToast(
        "Destination Limit Reached",
        `Your ${currentPlan.name} plan allows up to ${currentPlan.destinationLimit} destinations.`,
      );
      return;
    }
    const created = {
      id: `ep_${crypto.randomUUID()}`,
      name: newDestName.trim(),
      url: newDestUrl.trim(),
      status: "Active",
      successRate: 0,
      avgLatency: 0,
      rateLimit: "60 req/s",
      concurrency: "2 / 12 permits",
      circuitState: "Closed",
      queueDepth: 0,
      oldestPending: "0ms",
      secret: generatePreviewSigningSecret(),
      events24h: 0,
      lastDelivery: "Never",
      subscribedTypes: ["*"],
      autoReplay: {
        enabled: replayAccess.automatic && newDestAutoReplayEnabled,
        mode: newDestAutoReplayMode,
        maxAttempts: Number(newDestAutoReplayMaxAttempts) || 5,
        windowHours: 24,
      },
    };
    setEndpoints((prev) => [...prev, created]);
    setNewDestName("");
    setNewDestUrl("");
    setShowAddDestModal(false);
    triggerToast(
      "Destination Registered",
      `"${created.name}" provisioned (${
        created.autoReplay.enabled
          ? "Auto-Replay enabled"
          : "Manual Replay only"
      }).`,
    );
  };


  return {
    canDestination, mutateDestination, handleToggleEndpoint,
    handleUpdateEndpointAutoReplay, handleRotateEndpointSecret, handleCreateDestination,
  };
}
