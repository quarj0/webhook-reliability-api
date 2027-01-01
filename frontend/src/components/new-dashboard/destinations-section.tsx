/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { ReplayTriggerHelp } from "./replay-trigger-help";
import { useState } from 'react';
import { PlanUpgradeNotice, usePlanRestriction, usePlanRestrictionResolver } from './plan-upgrade';
import { DestinationIdRow } from './destination-id-row';
import { DestinationSecretStepupDialog } from './destination-secret-stepup-dialog';
import { DestinationHealth } from "./destination-health";
import { DestinationMTLS } from './destination-mtls';
import { SignedDestinationTest } from './signed-destination-test';
import { PollingDestinationCard } from './polling-destination-card';
import { Check, Copy, Eye, EyeOff, Pause, Play, Plus, RefreshCw, Send, Trash2, Webhook } from 'lucide-react';
import { StatusPill } from './ui-primitives';
import { formatSuccessLatency, formatQueueDepth } from '@/lib/destination-observability';

export function DestinationsSection({
  sectionId, triggerToast, currentPlan, endpoints, canDestination, setShowAddDestModal,
  isSandboxEnv, replayAccess, setActiveNav,
  setTestDestId, setTestEventType, setResourceEdit, setResourceDelete,
  handleToggleEndpoint, handleSimulateRecovery, live, revealedSecrets,
  activeProjectId, setRevealedSecrets,
  handleRotateEndpointSecret, handleUpdateEndpointAutoReplay, copyToClipboard, copiedId,
  handleRevealEndpointSecret, handleCopyEndpointSecret, hideEndpointSecret, secretAction, rotationUnconfirmed, secretReauthRequired,
  activeStepup, stepupCode, setStepupCode, stepupError, startStepup, submitStepup, closeStepup, liveDestinationBusy,
  testRequestIds,
}) {
  const [policyDrafts, setPolicyDrafts] = useState({});
  const recoveryMetricsLocked = usePlanRestriction("advanced_recovery");
  const isPlanRestricted = usePlanRestrictionResolver();
  const capacityFeature = isSandboxEnv && ["free","flex"].includes(currentPlan.id) && endpoints.length >= currentPlan.destinationLimit
    ? (currentPlan.id === "free" ? "destination_capacity" : "team_destination_capacity") : null;
  const sweepsLocked = usePlanRestriction("scheduled_replay", false);
  const [savingReplay, setSavingReplay] = useState(null);
  const [testDestination, setTestDestination] = useState(null);
  const [mtlsDestination, setMTLSDestination] = useState(null);
  const testKey = testDestination ? `${testDestination.projectId}:${testDestination.id}` : null;
  const pollingOnly = live && sectionId === "polling";
  const mtlsOnly = live && sectionId === "mtls";
  const visible = pollingOnly ? endpoints.filter(ep => ep.transport === "polling")
    : mtlsOnly ? endpoints.filter(ep => ep.transport === "http") : endpoints;
  return (
                <div className="space-y-4">
                  {live && activeStepup && <DestinationSecretStepupDialog
                    pending={activeStepup} code={stepupCode} setCode={setStepupCode}
                    error={stepupError} start={startStepup} submit={submitStepup}
                    close={closeStepup} busy={liveDestinationBusy}/>}
                  {live && secretReauthRequired && <div role="status" className="rounded-lg border border-zinc-800 p-3 text-xs text-zinc-300">
                    Sign in again to verify sensitive signing-secret actions. <a className="underline text-indigo-400" href={"/login?next=" + encodeURIComponent("/dashboard?mode=production&section=destinations&destination_project=" + activeProjectId)}>Sign in again</a>
                  </div>}
                  {pollingOnly || mtlsOnly ? (
                    <div className="space-y-3 rounded-xl border border-zinc-800 p-4 text-xs text-zinc-300">
                      {pollingOnly ? <>
                        <p>Pull events from a private network and manage consumer credentials for each stream.</p>
                        <button disabled={!canDestination("create") || !canDestination("pollingCreate")}
                          className="rounded-lg bg-indigo-600 px-3 py-2 text-white disabled:opacity-50"
                          onClick={() => setShowAddDestModal(true)}>Register Polling Stream</button>
                        {!canDestination("pollingCreate") && <p>Polling registration is unavailable for this project or role.</p>}
                      </> : <>
                        <p>Manage client certificates for outbound HTTPS deliveries.</p>
                        {!canDestination("mtls") && <p>Certificate management is unavailable for these destinations or your role.</p>}
                        <button className="text-indigo-300 underline" onClick={() => setActiveNav("security")}>Check inbound mTLS in API Keys &amp; Security</button>
                      </>}
                      {!visible.length && <p>{pollingOnly ? "No polling streams to display." : "No HTTP destinations to display."}</p>}
                      <button className="block text-indigo-300 underline" onClick={() => setActiveNav("destinations")}>View all destinations</button>
                    </div>
                  ) : <>
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <p className="text-xs text-zinc-400">
                        Using{" "}
                        <strong className="text-zinc-100 font-mono">
                          {endpoints.length}
                        </strong>{" "}
                        of{" "}
                        <span className="font-mono">
                          {currentPlan.destinationLimit}
                        </span>{" "}
                        destinations on {currentPlan.name} plan • Configure
                        optional <strong>Auto-Replay</strong> per endpoint
                      </p>
                    </div>
                    <button
                      disabled={!canDestination("create") || !!capacityFeature}
                      onClick={() => setShowAddDestModal(true)}
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                    >
                      <Plus className="w-3.5 h-3.5" />
                      Register Destination
                    </button>
                  </div>

                  {endpoints.length === 0 && (
                    <div className="p-10 rounded-xl bg-[#111113] border border-dashed border-zinc-800 text-center space-y-2.5">
                      <Webhook className="w-6 h-6 text-zinc-500 mx-auto" />
                      <h3 className="text-sm font-semibold text-zinc-200">
                        No outbound destinations yet
                      </h3>
                      <p className="text-xs text-zinc-400 max-w-md mx-auto">
                        Register an HTTPS receiver endpoint to generate an
                        HMAC-SHA256 signing secret and customize auto-replay
                        behavior.
                      </p>
                      <button
                        type="button"
                        disabled={!canDestination("create") || !!capacityFeature}
                        onClick={() => setShowAddDestModal(true)}
                        className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer mt-1"
                      >
                        <Plus className="w-3.5 h-3.5" />
                        Register First Destination
                      </button>
                    </div>
                  )}

                  </>}

                  {capacityFeature && <PlanUpgradeNotice feature={capacityFeature} />}

                  <div className="space-y-3">
                    {visible.map((ep) => {
                      if (mtlsOnly) return (
                        <article key={ep.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-zinc-800 bg-[#111113] p-4">
                          <h3 className="break-all text-sm font-semibold">{ep.name}</h3>
                          {canDestination("mtls") && <button type="button" className="rounded-lg border border-zinc-700 px-3 py-2 text-xs"
                            aria-label={"Client certificate " + ep.name}
                            onClick={() => setMTLSDestination({id:ep.id,name:ep.name,projectId:activeProjectId})}>
                            Client certificate
                          </button>}
                        </article>
                      );
                      if (live && ep.transport === "polling") return (
                        <PollingDestinationCard key={activeProjectId + ":" + ep.id}
                          projectId={activeProjectId} item={ep} canEdit={canDestination("edit")} copyToClipboard={copyToClipboard}
                          onEdit={()=>setResourceEdit({kind:"destination",item:ep})}
                          onToggle={()=>handleToggleEndpoint(ep.id)} />
                      );
                      const copyId = "destination-secret:" + ep.id;
                      const hasSecret = typeof ep.secret === "string" && ep.secret.length > 0;
                      const isRevealed = !!revealedSecrets[ep.id] && (!live || hasSecret);
                      const autoPolicy = ((live || replayAccess.automatic) &&
                        ep.autoReplay) || {
                        enabled: false,
                        mode: "on-recovery",
                        maxAttempts: 5,
                        windowHours: 24,
                      };
                      const automaticReplayLocked = isPlanRestricted("automatic_replay", live ? autoPolicy.included : undefined);
                      const scheduledReplayLocked = !automaticReplayLocked && sweepsLocked && live && autoPolicy.configurable;
                      const policyKey = activeProjectId + ":" + ep.id;
                      const policyDraft = live ? policyDrafts[policyKey] : undefined;
                      const selectedMode = policyDraft?.mode ?? autoPolicy.mode;
                      const selectedCap = policyDraft?.maxAttempts ?? autoPolicy.maxAttempts;
                      const updatePolicy = (patch) => {
                        if (!live) return handleUpdateEndpointAutoReplay(ep.id, patch);
                        if (!autoPolicy.configurable || !canDestination("edit")) return;
                        const next = {mode:selectedMode,maxAttempts:selectedCap,...patch};
                        if (!autoPolicy.availableModes.includes(next.mode) || !Number.isSafeInteger(next.maxAttempts) ||
                            next.maxAttempts < 1 || next.maxAttempts > autoPolicy.planMaxAttempts) {
                          setPolicyDrafts(prev => ({...prev,[policyKey]:next}));
                          return;
                        }
                        setPolicyDrafts(prev => {const copy={...prev};delete copy[policyKey];return copy;});
                        handleUpdateEndpointAutoReplay(ep.id, next);
                      };
                      return (
                        <div
                          key={ep.id}
                          id={"destination-"+ep.id} tabIndex={-1}
                          className="focus:ring-2 focus:ring-indigo-500 p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3"
                        >
                          <div className="flex flex-wrap items-start justify-between gap-3">
                            <div className="min-w-0 max-w-full">
                              <div className="flex items-center gap-2 flex-wrap">
                                <h3 className="text-sm font-semibold text-zinc-100">
                                  {ep.name}
                                </h3>
                                <StatusPill status={ep.status} />
                                <StatusPill status={ep.circuitState} />
                                <StatusPill
                                  status={
                                    live ? (autoPolicy.status ?? "Auto-Replay Unavailable")
                                      : autoPolicy.enabled ? "Auto-Replay ON" : "Manual Only"
                                  }
                                />
                              </div>
                              <p className="font-mono text-xs text-zinc-400 mt-1 break-all">
                                {ep.url}
                              </p>
                              {live && <DestinationIdRow id={ep.id} name={ep.name} copyToClipboard={copyToClipboard} />}
                            </div>

                            <div className="flex flex-wrap items-center gap-2">
                              {live && ep.transport === "http" && canDestination("mtls") && (
                                <button type="button" className="px-2.5 py-1.5 rounded-lg border border-zinc-800 text-xs"
                                  aria-label={"Client certificate " + ep.name}
                                  onClick={() => setMTLSDestination({id:ep.id,name:ep.name,projectId:activeProjectId})}>
                                  Client certificate
                                </button>
                              )}
                              <button
                                type="button"
                                disabled={!canDestination("edit")}
                                aria-label={"Edit destination " + ep.name}
                                onClick={() =>
                                  setResourceEdit({
                                    kind: "destination",
                                    item: ep,
                                  })
                                }
                                className="px-2.5 py-1.5 rounded-lg border border-zinc-800 text-xs"
                              >
                                Edit
                              </button>
                              <button
                                type="button"
                                disabled={!canDestination("remove")}
                                aria-label={"Delete destination " + ep.name}
                                onClick={() =>
                                  setResourceDelete({
                                    kind: "destination",
                                    item: ep,
                                  })
                                }
                                className="px-2.5 py-1.5 rounded-lg border border-zinc-800 text-rose-300"
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                              </button>
                              <button
                                disabled={
                                  ep.status === "Paused" || (live ? !canDestination("test") : !isSandboxEnv)
                                }
                                onClick={() => {
                                  if (live) {
                                    if (!canDestination("test")) return;
                                    const key = `${activeProjectId}:${ep.id}`;
                                    if (!testRequestIds.current.has(key)) testRequestIds.current.set(key, crypto.randomUUID());
                                    setTestDestination({ ...ep, projectId: activeProjectId, requestId: testRequestIds.current.get(key) });
                                    return;
                                  }
                                  setTestDestId(ep.id);
                                  setTestEventType("webhook.test");
                                  setActiveNav("test-studio");
                                }}
                                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700/80 text-xs text-zinc-200 cursor-pointer"
                              >
                                <Send className="w-3 h-3 text-indigo-400" />
                                Test
                              </button>
                              <button
                                disabled={!canDestination("edit")}
                                onClick={() => handleToggleEndpoint(ep.id)}
                                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700/80 text-xs text-zinc-200 cursor-pointer"
                              >
                                {ep.status === "Paused" ? (
                                  <>
                                    <Play className="w-3 h-3 text-emerald-400" />
                                    Resume
                                  </>
                                ) : (
                                  <>
                                    <Pause className="w-3 h-3 text-amber-400" />
                                    Pause
                                  </>
                                )}
                              </button>
                            </div>
                          </div>

                          {isSandboxEnv &&
                            ep.status !== "Paused" &&
                            (ep.status !== "Active" ||
                              ep.circuitState !== "Closed") && (
                              <button
                                type="button"
                                className="text-xs text-indigo-300 hover:text-indigo-100"
                                onClick={() => handleSimulateRecovery(ep.id)}
                              >
                                Simulate Endpoint Recovery
                              </button>
                            )}
                          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 pt-1 text-xs">
                            <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                              <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                                Success / Latency
                              </span>
                              <span className="font-mono text-zinc-200 mt-0.5 block"
                                title={live ? "Terminal delivery success and mean receiver response over the retained 24-hour cohort" : undefined}>
                                {formatSuccessLatency(ep.successRate, ep.avgLatency)}
                              </span>
                            </div>
                            <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                              <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                                {live ? "Dispatch concurrency" : "Rate & Concurrency"}
                              </span>
                              <span className="font-mono text-zinc-200 mt-0.5 block"
                                title={live ? "Maximum simultaneous requests at the last observation. This does not set a requests-per-second limit." : undefined}>
                                {recoveryMetricsLocked ? "Requires Team" : live ? ep.concurrency : `${ep.rateLimit} • ${ep.concurrency}`}
                              </span>
                            </div>
                            <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800">
                              <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                                Queue / Oldest Age
                              </span>
                              <span className="font-mono text-zinc-200 mt-0.5 block"
                                title={recoveryMetricsLocked ? "Queue depth and oldest pending age are reported with Team recovery." : undefined}>
                                {recoveryMetricsLocked ? "Requires Team" : `${formatQueueDepth(ep.queueDepth)} • ${ep.oldestPending}`}
                              </span>
                            </div>
                            <div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800 flex items-center justify-between gap-2">
                              <div className="min-w-0">
                                <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                                  {ep.signingProtocol === "standard_webhooks" ? "Standard Webhooks Signing Secret" : "HMAC Signing Secret"}
                                </span>
                                <span
                                  data-testid={
                                    live && isRevealed && ep.secret
                                      ? "one-time-destination-secret"
                                      : undefined
                                  }
                                  className="font-mono text-[11px] text-zinc-300 truncate block mt-0.5"
                                >
                                  {isRevealed && hasSecret
                                    ? ep.secret
                                    : "whsec_••••••••••••••••••••"}
                                </span>
                              </div>
                              <div className="flex items-center gap-1 shrink-0" aria-busy={secretAction?.id === ep.id}>
                                {secretAction?.id === ep.id && <span role="status" className="sr-only">{secretAction.action === "rotate" ? "Rotating secret" : "Retrieving secret"}</span>}
                                <button
                                  type="button"
                                  disabled={live ? !canDestination("reveal") : !hasSecret}
                                  onClick={() => {
                                    if (live) void handleCopyEndpointSecret(ep.id);
                                    else if (hasSecret) void copyToClipboard(ep.secret, copyId);
                                  }}
                                  className="inline-flex min-h-7 min-w-7 items-center justify-center rounded text-zinc-400 hover:text-zinc-200 disabled:opacity-40"
                                  title={(live ? canDestination("reveal") : hasSecret) ? "Copy Signing Secret" : "Signing secret unavailable to copy"}
                                  aria-label="Copy Signing Secret"
                                >
                                  {secretAction?.id === ep.id && secretAction.action === "copy" ? <RefreshCw className="w-3.5 h-3.5 animate-spin" aria-hidden="true" /> : copiedId === copyId ? <Check className="w-3.5 h-3.5 text-emerald-400" aria-hidden="true" /> : <Copy className="w-3.5 h-3.5" aria-hidden="true" />}
                                </button>
                                <button
                                  type="button"
                                  disabled={live && !isRevealed && !canDestination("reveal")}
                                  onClick={() => {
                                    if (live) {
                                      if (isRevealed) hideEndpointSecret(ep.id);
                                      else void handleRevealEndpointSecret(ep.id);
                                      return;
                                    }
                                    setRevealedSecrets(prev => ({...prev,[ep.id]:!prev[ep.id]}));
                                  }}
                                  className="inline-flex min-h-7 min-w-7 items-center justify-center rounded text-zinc-400 hover:text-zinc-200 disabled:opacity-40"
                                  aria-label={isRevealed ? "Hide Signing Secret" : "Reveal Signing Secret"}
                                  title={isRevealed ? "Hide Signing Secret" : "Reveal Signing Secret"}
                                >
                                  {secretAction?.id === ep.id && secretAction.action === "reveal" ? <RefreshCw className="w-3.5 h-3.5 animate-spin" aria-hidden="true" /> : isRevealed ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
                                </button>
                                <button
                                  type="button"
                                  disabled={!canDestination("rotate") || (live && (!ep.updatedAt || rotationUnconfirmed(ep.id)))}
                                  onClick={() =>
                                    handleRotateEndpointSecret(ep.id)
                                  }
                                  className="p-1 text-zinc-400 hover:text-amber-300 cursor-pointer"
                                  title={live && rotationUnconfirmed(ep.id) ? "Verify current signing secret before another rotation" : "Rotate Signing Secret"}
                                  aria-label="Rotate Signing Secret"
                                >
                                  <RefreshCw className={"w-3.5 h-3.5 " + (secretAction?.id === ep.id && secretAction.action === "rotate" ? "animate-spin" : "")} />
                                </button>
                              </div>
                            </div>
                          </div>

                          {live && activeProjectId && ep.transport === "http" && !recoveryMetricsLocked && (
                            <DestinationHealth key={activeProjectId + ":" + ep.id + ":" + ep.status}
                              project={activeProjectId} destination={ep.id} />
                          )}
                          {!live && <PlanUpgradeNotice feature="advanced_recovery" showBillingLink={!automaticReplayLocked && !scheduledReplayLocked} />}

                          {/* Replace a confirmed plan-locked control with its upgrade path. */}
                          {automaticReplayLocked ? live ? null : <PlanUpgradeNotice feature="automatic_replay" included={live ? autoPolicy.included : undefined} /> : <div className="p-3 rounded-lg bg-[#09090b] border border-zinc-800/90 flex flex-wrap items-center justify-between gap-3 text-xs">
                            <div className="flex items-center gap-2.5">
                              <button
                                type="button"
                                disabled={
                                  live
                                    ? !ep.autoReplayAvailable ||
                                      !canDestination("edit")
                                    : !replayAccess.automatic
                                }
                                onClick={async () => {
                                  const nextEnabled = !autoPolicy.enabled;
                                  if (live) {
                                    setSavingReplay(policyKey);
                                    try { await handleUpdateEndpointAutoReplay(ep.id, {enabled: nextEnabled}); }
                                    finally { setSavingReplay(null); }
                                    return;
                                  }
                                  handleUpdateEndpointAutoReplay(ep.id, {enabled: nextEnabled});
                                  triggerToast(
                                    nextEnabled
                                      ? "Auto-Replay Enabled"
                                      : "Auto-Replay Disabled",
                                    nextEnabled
                                      ? `${ep.name} will automatically replay failed events without duplicate credit charges.`
                                      : `${ep.name} switched to Manual Replay only (failed events stay in DLQ).`,
                                  );
                                }}
                                className={`px-2.5 py-1 rounded-md font-mono text-[11px] border transition-colors cursor-pointer ${
                                  autoPolicy.enabled
                                    ? "bg-indigo-600/20 text-indigo-200 border-indigo-500/40"
                                    : "bg-zinc-900 text-zinc-400 border-zinc-700 hover:text-zinc-200"
                                }`}
                              >
                                {live && savingReplay === policyKey ? "Auto-Replay: Saving…" : !(live
                                  ? ep.autoReplayAvailable ||
                                    autoPolicy.enabled
                                  : replayAccess.automatic)
                                  ? "Auto-Replay: Unavailable"
                                  : autoPolicy.enabled
                                    ? "Auto-Replay: Enabled"
                                    : "Auto-Replay: Off (Opt-in)"}
                              </button>
                              <span className="text-zinc-400">
                                {live
                                  ? !autoPolicy.policyKnown ? "Recovery policy unavailable"
                                    : autoPolicy.effective ? `Eligible HTTP 5xx failures • ${autoPolicy.windowHours}h recovery window`
                                    : autoPolicy.status === "Manual Only" ? "Automatic replay is not active"
                                    : autoPolicy.status
                                  : autoPolicy.enabled
                                    ? "Automatically drains DLQ with zero duplicate credit charges"
                                    : "Strict idempotency mode — failed events wait for manual replay"}
                              </span>
                            </div>

                            {(autoPolicy.enabled || (live && autoPolicy.policyKnown && autoPolicy.mode)) && (
                              <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
                                <select
                                  aria-label="Auto-Replay trigger"
                                  disabled={live && (!autoPolicy.configurable || !canDestination("edit"))}
                                  value={selectedMode}
                                  onChange={(e) => {
                                    updatePolicy({mode: e.target.value});
                                    if (live) return;
                                    triggerToast(
                                      "Auto-Replay Trigger Updated",
                                      `Updated trigger strategy for ${ep.name}.`,
                                    );
                                  }}
                                  className="bg-[#111113] border border-zinc-800 rounded px-2 py-1 text-zinc-200 cursor-pointer"
                                >
                                  {live ? (
                                    <>
                                      {!autoPolicy.availableModes?.includes(autoPolicy.mode) &&
                                        <option value={autoPolicy.mode} disabled={autoPolicy.configurable}>
                                          {autoPolicy.mode === "on-recovery" ? "Trigger: Successful Delivery" :
                                            autoPolicy.mode === "scheduled" ? "Trigger: Scheduled Backoff Sweeps" : "Trigger: —"}
                                        </option>}
                                      {autoPolicy.availableModes?.map(mode => <option key={mode} value={mode}>
                                        {mode === "scheduled" ? "Trigger: Scheduled Backoff Sweeps" : "Trigger: Successful Delivery"}
                                      </option>)}
                                    </>
                                  ) : (
                                    <>
                                      <option value="on-recovery">Trigger: When Endpoint Recovers</option>
                                      <option value="scheduled">Trigger: Scheduled Backoff Sweeps</option>
                                    </>
                                  )}
                                </select>

                                <select
                                  aria-label="Auto-Replay cap"
                                  disabled={live && (!autoPolicy.configurable || !canDestination("edit"))}
                                  value={selectedCap}
                                  onChange={(e) =>
                                    updatePolicy({maxAttempts: Number(e.target.value)})
                                  }
                                  className="bg-[#111113] border border-zinc-800 rounded px-2 py-1 text-zinc-300 cursor-pointer"
                                >
                                  {live ? (
                                    <>
                                      {(!autoPolicy.configurable || autoPolicy.maxAttempts > autoPolicy.planMaxAttempts) &&
                                        <option value={autoPolicy.maxAttempts} disabled={autoPolicy.configurable}>
                                          {typeof autoPolicy.maxAttempts === "number"
                                            ? `Cap: ${autoPolicy.maxAttempts} replay${autoPolicy.maxAttempts === 1 ? "" : "s"}`
                                            : "Cap: —"}
                                        </option>}
                                      {autoPolicy.configurable && Array.from({length:autoPolicy.planMaxAttempts}, (_,i) => i+1)
                                        .map(cap => <option key={cap} value={cap}>{`Cap: ${cap} replay${cap === 1 ? "" : "s"}`}</option>)}
                                    </>
                                  ) : (
                                    <>
                                      <option value={3}>Cap: 3 replays</option>
                                      <option value={5}>Cap: 5 replays</option>
                                      <option value={10}>Cap: 10 replays</option>
                                    </>
                                  )}
                                </select>
                                {selectedMode && <ReplayTriggerHelp scheduled={selectedMode==="scheduled"}/>}
                                {live && policyDraft && <span className="text-amber-300" role="status">Unsaved policy: choose a permitted trigger and cap.</span>}
                              </div>
                            )}
                          </div> }
                          {!live && scheduledReplayLocked && <PlanUpgradeNotice feature="scheduled_replay" included={false} />}
                        </div>
                      );
                    })}
                  </div>
                  {live && mtlsDestination && mtlsDestination.projectId === activeProjectId && canDestination("mtls") &&
                    endpoints.some(ep => ep.id === mtlsDestination.id && ep.transport === "http") &&
                    <DestinationMTLS key={mtlsDestination.projectId+":"+mtlsDestination.id}
                      projectId={mtlsDestination.projectId} destinationId={mtlsDestination.id}
                      destinationName={mtlsDestination.name} onClose={()=>setMTLSDestination(null)} />}
                  {live && testDestination && testKey && testDestination.projectId === activeProjectId && canDestination("test") &&
                    endpoints.some(ep => ep.id === testDestination.id && ep.status !== "Paused") && (
                    <SignedDestinationTest key={testKey} projectId={testDestination.projectId}
                      destinationId={testDestination.id} destinationName={testDestination.name}
                      requestId={testDestination.requestId}
                      onAccepted={() => {
                        if (testRequestIds.current.get(testKey) === testDestination.requestId) testRequestIds.current.delete(testKey);
                      }}
                      onClose={() => setTestDestination(null)} />
                  )}
                </div>
  );
}
