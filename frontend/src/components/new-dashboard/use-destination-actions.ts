/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { useEffect, useRef, useState } from 'react';
import { generatePreviewSigningSecret } from './use-preview-state';
import { recoverPreviewEvents } from './replay-policy';

export function useDestinationActions({
  live, activeProjectId, scope, activeScopeRef, activeNav, liveResources, liveRequest,
  endpoints, isSandboxEnv, replayAccess, setEndpoints, setEvents, triggerToast,
  setLiveSecrets, setRevealedSecrets, copyToClipboard, newDestName, newDestUrl, currentPlan,
  setShowAddDestModal, setNewDestName, setNewDestUrl,
  newDestAutoReplayEnabled, newDestAutoReplayMode, newDestAutoReplayMaxAttempts,
}) {
  const [liveDestinationBusy, setLiveDestinationBusy] = useState(false);
  const destinationWriteRef = useRef(false);
  const [secretReauthScope, setSecretReauthScope] = useState(null);
  const [secretAction, setSecretAction] = useState(null);
  const [stepup, setStepup] = useState(null);
  const [stepupCode, setStepupCode] = useState("");
  const [stepupError, setStepupError] = useState("");
  const [uncertainRotation, setUncertainRotation] = useState({});
  const secretIdentity = useRef({scope:"", generation:0});
  const secretResourceScope = live && ["destinations","overview"].includes(activeNav) &&
    liveResources.durableIdentity && liveResources.destinationPhase === "ready"
    ? JSON.stringify([scope, liveResources.durableIdentity]) : "";
  // A receipt or challenge from one view cannot survive navigation into the
  // other, even though both views share the same project entitlement.
  const nextSecretScope = secretResourceScope ? JSON.stringify([secretResourceScope,activeNav]) : "";
  if (secretIdentity.current.scope !== nextSecretScope)
    secretIdentity.current = {scope:nextSecretScope, generation:secretIdentity.current.generation+1};
  const revealTimers = useRef(new Map());
  useEffect(() => {
    const timers = revealTimers.current;
    const clearTimers = () => {
      for (const timer of timers.values()) clearTimeout(timer);
      timers.clear();
    };
    const conceal = () => {
      if (!nextSecretScope) return;
      clearTimers();
      secretIdentity.current = {...secretIdentity.current,generation:secretIdentity.current.generation+1};
      setLiveSecrets({});
      setRevealedSecrets({});
      setStepup(null); setStepupCode(""); setStepupError("");
    };
    const onVisibility = () => {
      if (document.visibilityState !== "visible") conceal();
    };
    document.addEventListener("visibilitychange",onVisibility);
    window.addEventListener("pagehide",conceal);
    return () => {
      document.removeEventListener("visibilitychange",onVisibility);
      window.removeEventListener("pagehide",conceal);
      clearTimers();
      // A mode/account transition may unmount the entire dashboard rather
      // than render a new scope. Invalidate any old network receipt there too.
      if (secretIdentity.current.scope===nextSecretScope)
        secretIdentity.current={...secretIdentity.current,generation:secretIdentity.current.generation+1};
    };
  }, [nextSecretScope]);

  function hideEndpointSecret(epId) {
    clearTimeout(revealTimers.current.get(epId));
    revealTimers.current.delete(epId);
    setLiveSecrets(prev => {
      const next = {...prev[activeProjectId]};
      delete next[epId];
      return {...prev, [activeProjectId]:next};
    });
    setRevealedSecrets(prev => ({...prev,[epId]:false}));
  }

  const rotationUnconfirmed = epId => uncertainRotation[secretResourceScope + ":" + epId] === true;
  async function requestSecretAction(action, epId, revision, proof) {
    if (!live || (activeNav !== "destinations" && (activeNav !== "overview" || action !== "copy" ||
        !endpoints.some(item=>item.id===epId && item.transport==="http"))) ||
        !canDestination(action === "rotate" ? "rotate" : "reveal") ||
        (action === "rotate" && rotationUnconfirmed(epId)) ||
        destinationWriteRef.current || !activeProjectId || !nextSecretScope || secretIdentity.current.scope !== nextSecretScope) return;
    destinationWriteRef.current = true;
    setLiveDestinationBusy(true);
    setSecretAction({id:epId, action});
    const generation = secretIdentity.current.generation;
    const current = () => activeScopeRef.current === scope && secretIdentity.current.scope === nextSecretScope &&
      secretIdentity.current.generation === generation;
    try {
      const result = await liveRequest("/api/dashboard/live", {
        method:"POST",
        body:JSON.stringify({
          destination_action: action === "rotate" ? "rotate" : "reveal",
          project_id:activeProjectId, destination_id:epId,
          ...(action === "rotate" ? {confirm:true, expected_updated_at:revision} : {}),
          ...(proof ?? {}),
        }),
      });
      if (!current()) return;
      setSecretReauthScope(null);
      setStepup(null); setStepupCode(""); setStepupError("");
      if (action === "rotate") {
        if (result?.id !== epId || !["pending","not_required"].includes(result?.projection_state))
          throw Error("Rotation outcome unavailable. Verify the current secret before trying again.");
        triggerToast("Signing Secret Rotated",
          "Update the receiving endpoint with the current signing secret." +
          (result.projection_state === "pending" ? " Delivery configuration refresh is pending." : ""));
        liveResources.refresh();
        return;
      }
      if (result?.id !== epId || typeof result.signing_secret !== "string" || !result.signing_secret)
        throw Error("Signing secret unavailable.");
      if (action === "copy") {
        const copied = await copyToClipboard(result.signing_secret, "destination-secret:" + epId,
          activeNav==="overview" ? "Open Destinations and choose Reveal Signing Secret to copy the displayed value manually." :
            "Choose Reveal Signing Secret and copy the displayed value manually.", current);
        if (copied && current()) setUncertainRotation(prev => ({...prev,[secretResourceScope + ":" + epId]:false}));
        return;
      }
      setUncertainRotation(prev => ({...prev,[secretResourceScope + ":" + epId]:false}));
      hideEndpointSecret(epId);
      setLiveSecrets(prev => ({...prev,[activeProjectId]:{...prev[activeProjectId],[epId]:result.signing_secret}}));
      setRevealedSecrets(prev => ({...prev,[epId]:true}));
      revealTimers.current.set(epId, setTimeout(() => {
        if (current()) hideEndpointSecret(epId);
      }, 60000));
    } catch (e) {
      if (!current()) return;
      if (e.code === "DESTINATION_REAUTH_REQUIRED" && ["email","totp"].includes(e.method)) {
        const exactRevision = revision ?? endpoints.find(item=>item.id===epId)?.updatedAt;
        if (!exactRevision) {triggerToast("Verification unavailable","Refresh the destination first.");return;}
        setStepup({scope:nextSecretScope,generation,action,id:epId,revision:exactRevision,method:e.method});
        setStepupCode(""); setStepupError("");
      } else if (e.code === "DESTINATION_REAUTH_REQUIRED" || e.status === 401) {
        setStepup(null); setSecretReauthScope(nextSecretScope);
        triggerToast("Fresh sign-in required", "Sign in again to verify this sensitive action.");
      } else if (proof && e.code === "DESTINATION_VERIFICATION_INVALID") {
        setStepupError("Invalid or expired code. Verify again or reopen this action.");
      } else if (action === "rotate") {
        setStepup(null);setStepupCode("");setStepupError("");
        setUncertainRotation(prev => ({...prev,[secretResourceScope + ":" + epId]:true}));
        triggerToast("Rotation not confirmed",
          "Refresh and verify the current signing secret before trying again.");
        liveResources.refresh();
      } else {
        triggerToast("Signing secret unavailable", e.message);
      }
    } finally {
      destinationWriteRef.current = false;
      setLiveDestinationBusy(false);
      setSecretAction(null);
    }
  }
  const activeStepup = stepup?.scope === nextSecretScope &&
    stepup.generation === secretIdentity.current.generation &&
    (activeNav !== "overview" || (stepup.action==="copy" && endpoints.some(item=>item.id===stepup.id && item.transport==="http"))) ? stepup : null;
  if (stepup && !activeStepup) {setStepup(null);setStepupCode("");setStepupError("");}
  const closeStepup = () => {
    if (destinationWriteRef.current) return;
    secretIdentity.current = {...secretIdentity.current,generation:secretIdentity.current.generation+1};
    setStepup(null); setStepupCode(""); setStepupError("");
  };
  const startStepup = async () => {
    const pending = activeStepup;
    if (!pending || destinationWriteRef.current) return;
    destinationWriteRef.current=true;setLiveDestinationBusy(true);setStepupError("");
    try {
      const result=await liveRequest("/api/dashboard/live",{method:"POST",body:JSON.stringify({
        destination_action:"challenge", project_id:activeProjectId,destination_id:pending.id,
        operation:pending.action==="rotate"?"rotate":"reveal",expected_updated_at:pending.revision,
        ...(pending.action==="rotate"?{confirm:true}:{}),
      })});
      if (secretIdentity.current.scope!==pending.scope || secretIdentity.current.generation!==pending.generation) return;
      if (result?.method!==pending.method || typeof result.challenge!=="string") throw Error("Verification unavailable.");
      setStepup({...pending, challenge:result.challenge, expiresAt:Date.now()+300000});
    } catch(e) {
      if(secretIdentity.current.scope===pending.scope && secretIdentity.current.generation===pending.generation) {
        if(e.status===401){setStepup(null);setSecretReauthScope(pending.scope);}
        else setStepupError(e.status===429?"Wait a minute before requesting another code.":e.message);
      }
    } finally {destinationWriteRef.current=false;setLiveDestinationBusy(false);}
  };
  const submitStepup = async () => {
    const pending=activeStepup;
    if(!pending?.challenge || Date.now()>=pending.expiresAt) {setStepupError("Code expired. Reopen the action.");return;}
    if(!new RegExp(pending.method==="totp"?"^[0-9]{6}$":"^[0-9]{8}$").test(stepupCode)) return;
    const proof={challenge:pending.challenge,code:stepupCode};
    setStepupCode("");setStepupError("");
    await requestSecretAction(pending.action,pending.id,pending.revision,proof);
  };
  const handleRevealEndpointSecret = epId => requestSecretAction("reveal", epId);
  const handleCopyEndpointSecret = epId => requestSecretAction("copy", epId);

  const canDestination = (action) =>
    !live ||
    (!liveDestinationBusy &&
      liveResources.destinationPhase === "ready" &&
      (!["reveal","rotate"].includes(action) || !!nextSecretScope) &&
      (action !== "rotate" || activeNav === "destinations") &&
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
      const ep = endpoints.find(item => item.id === epId);
      if (!canDestination("rotate") || rotationUnconfirmed(epId) || !ep?.updatedAt ||
          !window.confirm("Rotate this signing secret? Update your receiving endpoint with the new secret; deliveries may fail until it is updated.")) return;
      hideEndpointSecret(epId);
      await requestSecretAction("rotate", epId, ep.updatedAt);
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
      const form = new FormData(e.currentTarget);
      const standard = form.get("signing_protocol") === "standard_webhooks";
      if (standard && !canDestination("standardWebhooks")) return;
      const replayChoice = form.get("auto_replay_enabled");
      const recovery = liveResources.registrationRecovery;
      const trigger = form.get("auto_replay_trigger");
      const cap = Number(form.get("auto_replay_max_replays"));
      if (replayChoice !== null && (!recovery?.available || !recovery.configurable ||
          !["true", "false"].includes(replayChoice) || (replayChoice === "true" &&
            (!recovery.available_triggers.includes(trigger) || !Number.isSafeInteger(cap) ||
              cap < 1 || cap > recovery.plan_max_replays_per_event)))) {
        triggerToast("Automatic replay unavailable", "Choose a permitted recovery policy or reopen registration.");
        return;
      }
      const replay = replayChoice === "true" ? {
        auto_replay_enabled: true, auto_replay_trigger: trigger, auto_replay_max_replays: cap,
      } : replayChoice === "false" ? {auto_replay_enabled: false} : {};
      try {
        await mutateDestination("create", {
          name: newDestName.trim(),
          url: newDestUrl.trim(),
          ...(standard ? { signing_protocol: "standard_webhooks" } : {}),
          ...replay,
        });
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
    handleRevealEndpointSecret, handleCopyEndpointSecret, hideEndpointSecret,
    secretAction, rotationUnconfirmed, activeStepup, stepupCode, setStepupCode,
    stepupError, startStepup, submitStepup, closeStepup, liveDestinationBusy, secretReauthRequired: !!nextSecretScope && secretReauthScope === nextSecretScope,
  };
}
