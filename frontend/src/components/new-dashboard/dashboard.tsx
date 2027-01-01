/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
"use client";

import { productionSection } from "./production-sections";
import { historyRanges } from "@/lib/delivery-throughput";
import { allowanceUsed, flexBalance } from "@/lib/dashboard-allowance";
import { useWorkspaceAllowance } from "./use-workspace-allowance";
import { publicAccountId } from "@/lib/account-profile";

import { useState, useEffect, useMemo, useCallback, useRef } from "react";

import { hookstrideApi } from "./preview-client";
import { useDestinationActions } from "./use-destination-actions";
import { useProjectActions } from "./use-project-actions";
import { useDashboardDerived } from "./use-dashboard-derived";
import { useDashboardState } from "./use-dashboard-state";
import { useBillingAccountActions } from "./use-billing-account-actions";
import { useDeliveryActions } from "./use-delivery-actions";
import { useSourceCatalog } from "./use-source-catalog";
import { buildPreviewProviders } from "./preview-providers";
import { useResourceActions } from "./use-resource-actions";
import { liveRequest } from "./live-dashboard-api";
import { buildTrafficSeries } from "./delivery-telemetry";
import { useLiveThroughput } from "./use-live-throughput";
import {
  FLEX_UNIT_CREDITS,
  FLEX_UNIT_PRICE,
  PLAN_TIERS,
  INITIAL_BILLING_RECORDS,
} from "./dashboard-preview-data";
import { LiveStateContext } from "./use-preview-state";
import { usePreviewBillingState } from "@/lib/preview-billing-state";
import { DashboardView } from "./dashboard-view";
import { useManagedTesting } from "./managed-testing";
import { buildDashboardNavigation } from "./dashboard-navigation";
import { useDashboardLocation } from "./use-dashboard-location";



export default function App({
  initialEnvironment = "Testing",
  authenticated = false,
} = {}) {
  const {
    ready, activeEnvironment, setActiveEnvironment, activeNav, setActiveNav, billingReturn, clearBillingReturn,
  } = useDashboardLocation(initialEnvironment);
  const previewBilling = usePreviewBillingState(activeEnvironment, INITIAL_BILLING_RECORDS, !authenticated);
  if (!ready)
    return (
      <div
        className="hs-dashboard min-h-screen bg-[#09090b]"
        aria-busy="true"
      />
    );
  const live = authenticated && activeEnvironment === "Production";
  const managedTesting = authenticated && activeEnvironment === "Testing";
  return (
    <LiveStateContext.Provider value={live || managedTesting}>
      <EnvironmentDashboard
        key={activeEnvironment}
        live={live}
        authenticated={authenticated}
        managedTesting={managedTesting}
        activeEnvironment={activeEnvironment}
        setActiveEnvironment={setActiveEnvironment}
        activeNav={activeNav}
        setActiveNav={setActiveNav}
        previewBilling={previewBilling}
        billingReturn={billingReturn}
        clearBillingReturn={clearBillingReturn}
      />
    </LiveStateContext.Provider>
  );
}

// Keep authenticated delivery reads and one-time secrets out of preview storage.
export function ProductionDelivery({supportSession, inventory, resourceCache, activeNav, setActiveNav, setActiveEnvironment, productionProject, setProductionProject, billingReturn, clearBillingReturn}) {
  const billing = usePreviewBillingState("Production", INITIAL_BILLING_RECORDS, false);
  return (
    <LiveStateContext.Provider value={true}>
      <EnvironmentDashboard supportSession={supportSession} inventory={inventory} resourceCache={resourceCache} activeEnvironment="Production" live authenticated managedTesting={false}
        sectionId={activeNav} activeNav={productionSection(activeNav)?.owner ?? activeNav} setActiveNav={setActiveNav} setActiveEnvironment={setActiveEnvironment}
        productionProject={productionProject} setProductionProject={setProductionProject}
        previewBilling={billing} billingReturn={billingReturn} clearBillingReturn={clearBillingReturn} />
    </LiveStateContext.Provider>
  );
}

// The actual signed-in Testing Studio uses the managed Testing inventory.
export function TestingStudioDelivery({supportSession, activeNav, setActiveNav, setActiveEnvironment, billingReturn, clearBillingReturn}) {
  const billing = usePreviewBillingState("Testing", INITIAL_BILLING_RECORDS, false);
  return (
    <LiveStateContext.Provider value={true}>
      <EnvironmentDashboard supportSession={supportSession} activeEnvironment="Testing" live={false} authenticated managedTesting
        activeNav={activeNav} setActiveNav={setActiveNav} setActiveEnvironment={setActiveEnvironment}
        previewBilling={billing} billingReturn={billingReturn} clearBillingReturn={clearBillingReturn} />
    </LiveStateContext.Provider>
  );
}

function EnvironmentDashboard({
  supportSession, inventory, resourceCache,
  productionProject,
  setProductionProject,
  previewBilling,
  billingReturn,
  clearBillingReturn,
  activeEnvironment,
  setActiveEnvironment,
  activeNav,
  sectionId = activeNav,
  setActiveNav,
  live,
  authenticated,
  managedTesting,
}) {
  const {
    liveInventory,
    liveAccount,
    projectSaving,
    setProjectSaving,
    mobileNavOpen,
    setMobileNavOpen,
    probingRoute,
    setProbingRoute,
    storageError,
    isSandboxEnv,
    setUserAccount,
    userAccount,
    profileNameInput,
    setProfileNameInput,
    newEmailInput,
    setNewEmailInput,
    emailVerifyCode,
    setEmailVerifyCode,
    previewEmailChallenge,
    setPreviewEmailChallenge,
    showDeleteAccountModal,
    setShowDeleteAccountModal,
    deleteAccountConfirmText,
    setDeleteAccountConfirmText,
    setAccountDeletedScreen,
    accountDeletedScreen,
    workspace,
    setWorkspace,
    workspaceNameInput,
    setWorkspaceNameInput,
    setProjects,
    projects,
    previewAccountUsage,
    setAccountUsage,
    setActiveProjectId,
    activeProjectId,
    showCreateProjectModal,
    setShowCreateProjectModal,
    newProjectName,
    setNewProjectName,
    projectToDelete,
    setProjectToDelete,
    deleteConfirmSlug,
    setDeleteConfirmSlug,
    scope,
    liveResources,
    deadLetterQueue,
    setSources,
    clearSources,
    setEndpoints,
    clearEndpoints,
    setConnections,
    clearConnections,
    connections,
    setLiveSecrets,
    activeScopeRef,
    endpoints,
    sources,
    issues,
    setIssues,
    clearIssues,
    alertChannels,
    setAlertChannels,
    clearAlertChannels,
    supportTickets,
    setSupportTickets,
    setEvents,
    clearEvents,
    events,
    selectedEventId,
    followReplay, setSelectedEventId,
    liveEventDetail,
    sourceQuery,
    setSourceQuery,
    sourceProviderFilter,
    setSourceProviderFilter,
    sourceStatusFilter,
    setSourceStatusFilter,
    sourceSortBy,
    setSourceSortBy,
    sourceViewMode,
    setSourceViewMode,
    sourcePage,
    setSourcePage,
    showAddSourceModal,
    setShowAddSourceModal,
    resourceEdit,
    setResourceEdit,
    resourceDelete,
    setResourceDelete,
    newSourceName,
    setNewSourceName,
    newSourceProvider: selectedNewSourceProvider,
    setNewSourceProvider,
    SOURCES_PER_PAGE,
    liveSearchState,
    setLogPage,
    setLogPageSize,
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
    logRange, setLogRange,
    logDestinationFilter,
    setLogDestinationFilter,
    timeWindow: requestedWindow,
    setTimeWindow,
    liveStreamActive,
    setLiveStreamActive,
    deliveryStreamStatus,
    clearStreamActive,
    setTestDestId,
    clearTestDestination,
    testDestId,
    testSource: selectedTestSource,
    setTestSource,
    clearTestSource,
    testEventType,
    setTestEventType,
    clearTestEventType,
    testSimulateStatus,
    setTestSimulateStatus,
    clearTestStatus,
    testPayloadJson,
    setTestPayloadJson,
    clearTestPayload,
    transformInputJson,
    setTransformInputJson,
    clearTransformInput,
    transformEnvelopeMode,
    setTransformEnvelopeMode,
    clearTransformEnvelope,
    transformTopicRename,
    setTransformTopicRename,
    clearTransformTopic,
    portalSubscribedEvents,
    setPortalSubscribedEvents,
    clearPortalSubscriptions,
    portalMerchantUrl,
    setPortalMerchantUrl,
    clearPortalUrl,
    portalTestReceipt,
    setPortalTestReceipt,
    clearPortalTestReceipt,
    revealedSecrets,
    setRevealedSecrets,
    copiedId,
    setCopiedId,
    showAddDestModal,
    setShowAddDestModal,
    newDestName,
    setNewDestName,
    newDestUrl,
    setNewDestUrl,
    newDestAutoReplayEnabled,
    setNewDestAutoReplayEnabled,
    newDestAutoReplayMode,
    setNewDestAutoReplayMode,
    newDestAutoReplayMaxAttempts,
    setNewDestAutoReplayMaxAttempts,
    teamMembers,
    setTeamMembers,
    inviteEmail,
    setInviteEmail,
    inviteRole,
    setInviteRole,
    memberToRemove,
    setMemberToRemove,
    apiKeys,
    setApiKeys,
    clearApiKeys,
    projectInventory,
    mfaEnabled,
    setMfaEnabled,
    ssrfProtection,
    setSsrfProtection,
    payloadRedaction,
    setPayloadRedaction,
    previewPlanId,
    setCurrentPlanId,
    flexCreditsChoice,
    setFlexCreditsChoice,
    previewFlexBalance,
    setFlexPurchasedBalance,
    billingRecords,
    setBillingRecords,
    supportPrompt,
    setSupportPrompt,
    supportReply,
    setSupportReply,
    toast,
    setToast,
  } = useDashboardState({ inventory, resourceCache, activeEnvironment, authenticated, live, activeNav, sectionId, previewBilling, productionProject, setProductionProject });
  const testing = useManagedTesting(managedTesting, liveInventory.memberships,
    liveInventory.status === "ready" ? (publicAccountId(liveInventory.account) ?? "") : "");
  const sourceCatalog = useSourceCatalog(!managedTesting && isSandboxEnv && (activeNav === "sources" || activeNav === "test-studio"));
  const previewProviders = useMemo(() => buildPreviewProviders(sourceCatalog.groups), [sourceCatalog.groups]);
  const newSourceProvider = previewProviders.names.includes(selectedNewSourceProvider)
    ? selectedNewSourceProvider
    : previewProviders.names[0];
  const testSource = !isSandboxEnv || selectedTestSource === "Internal" || previewProviders.names.includes(selectedTestSource)
    ? selectedTestSource
    : "Internal";
  const activeProject = useMemo(
    () => projects.find((p) => p.id === activeProjectId) || projects[0] || null,
    [projects, activeProjectId],
  );

  const hasProjects = projects.length > 0 && activeProject !== null;
  const liveMembership = managedTesting ? testing.workspace :
    liveInventory.memberships.find(
      (m) => m.account_id === activeProject?.accountId,
    ) ||
    (liveInventory.memberships.length === 1
      ? liveInventory.memberships[0]
      : null);
  const workspaceDisplayName =
    (authenticated ? liveMembership?.account_name : workspace.name)?.trim() || "Workspace";
  const canRenameWorkspace = !authenticated ||
    (liveInventory.status === "ready" && liveMembership?.role === "owner");
  const [workspaceSaving, setWorkspaceSaving] = useState(false);
  const workspaceWrite = useRef(false);
  const canCreateLive =
    liveInventory.status === "ready" &&
    liveInventory.capabilities?.create === true &&
    ["owner", "admin"].includes(liveMembership?.role) &&
    liveMembership?.can_create_project !== false;

  const quotaScope = live && liveInventory.status === "ready" && liveResources.durableIdentity ? liveResources.scopeKey : "";
  const quotaProject = liveInventory.projects.find(p => p.id === activeProjectId);
  const { allowance, stale: allowanceStale } = useWorkspaceAllowance(
    quotaScope, activeProjectId, quotaProject?.accountId ?? "",
    liveResources.usage?.allowance, liveResources.revision,
  );
  const currentPlanId = live
    ? allowance?.effective_plan || "unknown"
    : previewPlanId;
  const flexPurchasedBalance = live
    ? flexBalance(allowance)
    : previewFlexBalance;
  const accountUsage = live ? allowanceUsed(allowance) : previewAccountUsage;
  const currentPlan = useMemo(
    () =>
      PLAN_TIERS.find((p) => p.id === currentPlanId) ||
      (live
        ? {
            ...PLAN_TIERS[0],
            id: "unknown",
            name: "—",
            destinationLimit: "—",
            historyDays: "—",
            quotaLimit: 0,
          }
        : PLAN_TIERS[2]),
    [currentPlanId, live],
  );
  useEffect(() => {
    if (authenticated) setWorkspaceNameInput(liveMembership?.account_name || "");
    if (authenticated)
      setProfileNameInput(userAccount.fullName || "");
  }, [
    authenticated,
    liveMembership?.account_name,
    userAccount.fullName,
    setWorkspaceNameInput,
    setProfileNameInput,
  ]);

  const recordAccepted = useCallback(() => {
    setAccountUsage((prev) => prev + 1);
    setProjects((prev) =>
      prev.map((p) =>
        p.id === activeProjectId
          ? { ...p, eventsThisPeriod: (p.eventsThisPeriod || 0) + 1 }
          : p,
      ),
    );
    if (currentPlanId === "flex")
      setFlexPurchasedBalance((prev) => Math.max(0, prev - 1));
  }, [
    activeProjectId,
    currentPlanId,
    setAccountUsage,
    setProjects,
    setFlexPurchasedBalance,
  ]);
  const effectiveQuotaLimit = useMemo(
    () =>
      currentPlanId === "flex"
        ? flexPurchasedBalance
        : live
          ? typeof allowance?.event_quota === "number"
            ? allowance.event_quota
            : null
          : currentPlan.quotaLimit,
    [
      currentPlanId,
      flexPurchasedBalance,
      currentPlan.quotaLimit,
      live,
      allowance?.event_quota,
    ],
  );

  const flexCreditAmount = Number(flexCreditsChoice);
  const validFlexAmount =
    Number.isSafeInteger(flexCreditAmount) &&
    flexCreditAmount >= 5000 &&
    flexCreditAmount <= 1000000000 &&
    flexCreditAmount % 5000 === 0;
  const flexComputedPrice = validFlexAmount
    ? ((flexCreditAmount / FLEX_UNIT_CREDITS) * FLEX_UNIT_PRICE).toFixed(2)
    : "—";

  const triggerToast = (title, message) => {
    setToast({ title, message });
    setTimeout(() => {
      setToast((prev) => (prev?.title === title ? null : prev));
    }, 4000);
  };

  const handleSaveWorkspace = async () => {
    const name = workspaceNameInput.trim();
    if (!name || name.length > 120) {
      triggerToast("Invalid workspace name", "Enter a name of 1–120 characters.");
      return;
    }
    if (!canRenameWorkspace || workspaceWrite.current) return;
    if (authenticated) {
      const accountId = liveMembership.account_id;
      workspaceWrite.current = true;
      setWorkspaceSaving(true);
      try {
        const saved = await liveRequest("/api/workspaces/" + encodeURIComponent(accountId), {
          method: "PATCH",
          body: JSON.stringify({ name }),
        });
        if (saved?.id !== accountId || typeof saved.name !== "string" || !saved.name.trim())
          throw new Error("The workspace service did not confirm the saved name.");
        liveInventory.applyWorkspaceName(accountId, saved.name);
      } catch (error) {
        triggerToast("Workspace update failed", error.message);
        return;
      } finally {
        workspaceWrite.current = false;
        setWorkspaceSaving(false);
      }
    } else {
      setWorkspace((previous) => ({ ...previous, name }));
      setWorkspaceNameInput(name);
    }
    triggerToast("Workspace Updated", "Organization display name saved.");
  };

  const copyToClipboard = async (text, id, failureMessage = "Select the value and copy it manually.", isCurrent = () => true) => {
    if (!isCurrent()) return false;
    try {
      await navigator.clipboard.writeText(text);
      if (!isCurrent()) return false;
      setCopiedId(id);
      setTimeout(() => setCopiedId(null), 1800);
      return true;
    } catch {
      if (!isCurrent()) return false;
      triggerToast(
        "Clipboard Unavailable",
        failureMessage,
      );
      return false;
    }
  };

    // Simulated Live Event Stream when active (Testing Sandbox only when projects & endpoints exist)
    // Remove these comments after API is integrated. 
  useEffect(() => {
    if (
      authenticated ||
      accountDeletedScreen ||
      !liveStreamActive ||
      !isSandboxEnv ||
      !hasProjects ||
      endpoints.length === 0
    )
      return;
    const interval = setInterval(() => {
      const availableEndpoints = endpoints.filter(
        (ep) => ep.status === "Active" && ep.circuitState === "Closed",
      );
      if (!availableEndpoints.length) return;
      const sampleTypes = [
        {
          source: "Stripe",
          type: "charge.succeeded",
          ep: availableEndpoints[0],
          code: 200,
          status: "Delivered",
        },
        {
          source: "Paystack",
          type: "transfer.success",
          ep: availableEndpoints[0],
          code: 200,
          status: "Delivered",
        },
        {
          source: "GitHub",
          type: "push",
          ep: availableEndpoints[1] || availableEndpoints[0],
          code: 202,
          status: "Delivered",
        },
        {
          source: "Resend",
          type: "email.delivered",
          ep: availableEndpoints[2] || availableEndpoints[0],
          code: 200,
          status: "Delivered",
        },
      ];
      const pick = sampleTypes[Math.floor(Math.random() * sampleTypes.length)];
      if (!pick.ep) return;
      const randId = `evt_01${crypto.randomUUID().replaceAll("-", "")}`;
      const latency = 72 + Math.floor(Math.random() * 95);
      const newEvt = {
        id: randId,
        direction: "Inbound -> Outbound",
        source: pick.source,
        eventType: pick.type,
        destinationId: pick.ep.id,
        destinationName: pick.ep.name,
        destinationUrl: pick.ep.url,
        status: pick.status,
        httpCode: pick.code,
        latencyMs: latency,
        timing: { dnsMs: 4, tcpMs: 8, tlsMs: 14, receiverMs: latency - 26 },
        signatureVerified: true,
        idempotencyKey: `idem_${crypto.randomUUID()}`,
        timestamp: new Date().toISOString(),
        relativeTime: "just now",
        attempts: [
          {
            attempt: 1,
            timestamp: new Date().toTimeString().split(" ")[0],
            status: pick.code,
            durationMs: latency,
            note: "OK — Receipt acknowledged by receiver",
          },
        ],
        headers: {
          "Content-Type": "application/json",
          "X-HookStride-Event-Id": randId,
          "X-HookStride-Signature":
            "t=1734288500,v1=7a8b9c0d1e2f3a4b5c6d7e8f9a0b1c2d",
          "X-HookStride-Attempt": "1",
        },
        payload: {
          event: pick.type,
          source: pick.source.toLowerCase(),
          project: activeProject?.slug || "default",
          processed_at: new Date().toISOString(),
        },
      };
      setEvents((prev) => [newEvt, ...prev]);
      recordAccepted();
    }, 6500);
    return () => clearInterval(interval);
  }, [
    authenticated,
    accountDeletedScreen,
    liveStreamActive,
    isSandboxEnv,
    hasProjects,
    endpoints,
    activeProject?.slug,
    setEvents,
    recordAccepted,
  ]);

  const {
    envScopedEvents,
    selectedEvent,
    filteredEvents,
    dlqEvents,
    replayAccess,
    autoReplayEnabledCount,
    filteredSources,
    totalSourcePages,
    paginatedSources,
    sourceProviderCounts,
    transformedOutputPreview,
    currentTime,
  } = useDashboardDerived({
    events,
    live,
    deadLetterQueue,
    liveEventDetail,
    activeProjectId,
    selectedEventId,
    logStatusFilter,
    logSourceFilter,
    logRange,
    logDestinationFilter,
    logHttpClassFilter,
    logQuery,
    logSearchScope,
    currentPlanId,
    endpoints,
    isSandboxEnv,
    hasProjects,
    accountDeletedScreen,
    setEvents,
    sources,
    sourceQuery,
    sourceProviderFilter,
    sourceStatusFilter,
    sourceSortBy,
    sourcePage,
    setSourcePage,
    SOURCES_PER_PAGE,
    sourcePagination: liveResources.sourcePagination,
    sourceLoading: live && !liveResources.sourcesConfirmed,
    transformInputJson,
    transformEnvelopeMode,
    transformTopicRename,
  });

  const {
    handlePurchaseFlexCredits,
    handleSaveProfileName,
    handleRequestEmailChange,
    handleVerifyNewEmail,
    handleRevokeSession,
    handleConfirmDeleteAccount,
    accountBusy,
  } = useBillingAccountActions({
    flexCreditsChoice,
    validFlexAmount,
    flexCreditAmount,
    currentPlanId,
    flexPurchasedBalance,
    setCurrentPlanId,
    setFlexPurchasedBalance,
    setBillingRecords,
    triggerToast,
    FLEX_UNIT_CREDITS,
    FLEX_UNIT_PRICE,
    authenticated,
    profileNameInput,
    setUserAccount,
    setTeamMembers,
    newEmailInput,
    setPreviewEmailChallenge,
    setNewEmailInput,
    setEmailVerifyCode,
    userAccount,
    previewEmailChallenge,
    emailVerifyCode,
    deleteAccountConfirmText,
    setShowDeleteAccountModal,
    projects,
    clearSources,
    clearEndpoints,
    clearConnections,
    clearIssues,
    clearEvents,
    clearApiKeys,
    clearTestPayload,
    clearTransformInput,
    clearTransformEnvelope,
    clearTransformTopic,
    clearPortalSubscriptions,
    clearPortalUrl,
    clearPortalTestReceipt,
    clearStreamActive,
    clearTestSource,
    clearTestEventType,
    clearTestStatus,
    clearTestDestination,
    clearAlertChannels,
    setProjects,
    setActiveProjectId,
    setSupportTickets,
    setAccountUsage,
    setMfaEnabled,
    setSsrfProtection,
    setPayloadRedaction,
    setWorkspace,
    setAccountDeletedScreen,
    liveAccount,
    liveInventory,
  });

  const {
    handleDispatchTestWebhook,
    handleReplayEvent,
    handleBulkReplay,
    handleSimulateRecovery,
    canLiveReplay, canLiveBulk, eligibleIds, bulkCount, pendingBulkRetry, acceptedBulkCount, acceptedTrackingUnavailable, bulkReplayReceipts, clearBulkResult,
  } = useDeliveryActions({
    isSandboxEnv,
    triggerToast,
    testEventType,
    endpoints,
    testPayloadJson,
    testDestId,
    testSimulateStatus,
    testSource,
    setEndpoints,
    setEvents,
    recordAccepted,
    followReplay, setSelectedEventId,
    events,
    replayAccess,
    live, scope, activeScopeRef, activeProjectId, liveResources, liveRequest, activeNav, deadLetterQueue,
    replayIdentity: liveResources.durableIdentity && liveInventory.status==="ready" && publicAccountId(liveInventory.account) &&
      projects.find(p=>p.id===activeProjectId)?.accountId
      ? publicAccountId(liveInventory.account)+":"+projects.find(p=>p.id===activeProjectId).accountId : "",
  });

  const {
    canDestination,
    mutateDestination,
    handleToggleEndpoint,
    handleUpdateEndpointAutoReplay,
    handleRotateEndpointSecret,
    handleRevealEndpointSecret, handleCopyEndpointSecret, hideEndpointSecret,
    secretAction, rotationUnconfirmed, secretReauthRequired,
    activeStepup, stepupCode, setStepupCode, stepupError, startStepup, submitStepup, closeStepup, liveDestinationBusy,
    handleCreateDestination,
  } = useDestinationActions({
    live,
    activeProjectId,
    scope,
    activeScopeRef,
    activeNav: sectionId,
    liveResources,
    liveRequest,
    endpoints,
    isSandboxEnv,
    replayAccess,
    setEndpoints,
    setEvents,
    triggerToast,
    setLiveSecrets,
    setRevealedSecrets,
    copyToClipboard,
    newDestName,
    newDestUrl,
    currentPlan,
    setShowAddDestModal,
    setNewDestName,
    setNewDestUrl,
    newDestAutoReplayEnabled,
    newDestAutoReplayMode,
    newDestAutoReplayMaxAttempts,
  });
  const {
    handleCreateProject,
    handleConfirmDeleteProject,
  } = useProjectActions({
      live,
      canCreateLive,
      projectSaving,
      setProjectSaving,
      newProjectName,
      liveMembership,
      liveRequest,
      setActiveProjectId,
      setShowCreateProjectModal,
      setNewProjectName,
      liveInventory,
      triggerToast,
      projects,
      currentPlan,
      activeEnvironment,
      isSandboxEnv,
      setProjects,
      clearTestPayload,
      clearTransformInput,
      clearTransformEnvelope,
      clearTransformTopic,
      clearPortalSubscriptions,
      clearPortalUrl,
      clearPortalTestReceipt,
      clearStreamActive,
      clearTestSource,
      clearTestEventType,
      clearTestStatus,
      clearTestDestination,
      clearAlertChannels,
      projectToDelete,
      deleteConfirmSlug,
      setProjectToDelete,
      setDeleteConfirmSlug,
      clearSources,
      clearEndpoints,
      clearConnections,
      clearIssues,
      clearEvents,
      clearApiKeys,
      activeProjectId,
  });

  const handleProbeEndpointReadiness = async (endpointPath) => {
    setProbingRoute(true);
    try {
      const target = endpointPath.replace(
        "{projectId}",
        activeProject?.id || "proj_none",
      );
      await hookstrideApi.request(target);
      triggerToast(
        "Endpoint Active",
        `${target} responded cleanly and is ready for live traffic.`,
      );
    } catch (err) {
      triggerToast(
        "Awaiting Backend Merge",
        `${endpointPath} returned ${err.status || "Not Found"}. UI contract is ready once merged.`,
      );
    } finally {
      setProbingRoute(false);
    }
  };

  const handleExportLogs = async () => {
    if (live) {
      if (!liveSearchState?.exportURL || liveSearchState.notice) return;
      try {
        const result = await liveRequest(liveSearchState.exportURL);
        const href = URL.createObjectURL(new Blob([JSON.stringify(result,null,2)], {type:"application/json"}));
        const link = document.createElement("a");
        link.href = href;
        link.download = "hookstride-logs-"+activeProjectId+".json";
        link.click();
        setTimeout(()=>URL.revokeObjectURL(href),30000);
        if(result?.truncated) triggerToast("Partial export","Only the first 200 matches were exported. Narrow your filters.");
      } catch { triggerToast("Export unavailable","Check your permissions and filters, then try again."); }
      return;
    }
    const blob = new Blob([JSON.stringify(filteredEvents, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `hookstride-logs-${activeProject?.slug || "workspace"}.json`;
    link.click();
    URL.revokeObjectURL(url);
    triggerToast(
      "Logs Exported",
      `Exported ${filteredEvents.length} filtered log records as JSON.`,
    );
  };

  const {
    liveSourceBusy,
    canRenameSource,
    handleCreateSource,
    saveResourceEdit,
    confirmResourceDeletion,
    handlePopulateScaleSources,
  } = useResourceActions({
    previewProviders,
    live,
    liveResources,
    activeProjectId,
    activeScopeRef,
    scope,
    liveRequest,
    canDestination,
    mutateDestination,
    triggerToast,
    newSourceName,
    newSourceProvider,
    setNewSourceName,
    setShowAddSourceModal,
    setSourcePage,
    setSources,
    setConnections,
    setEndpoints,
    setResourceEdit,
    setResourceDelete,
    resourceDelete,
    setLiveSecrets,
    setRevealedSecrets,
    isSandboxEnv,
    sources,
  });

  const navSections = buildDashboardNavigation({
    live,
    events,
    dlqEvents,
    dlqCount: live ? deadLetterQueue.count : undefined,
    sources,
    issues,
    projects,
    activeEnvironment,
  });

  const catalog = live && liveInventory.status === "ready"
    ? liveInventory.projects.find(p => p.id === activeProjectId)?.planFeatures : null;
  const ranges = historyRanges(catalog?.plan ?? currentPlanId, catalog?.retention_days);
  const timeWindow = ranges.includes(requestedWindow) ? requestedWindow : "24h";
  const liveThroughput = useLiveThroughput(live && activeNav === "overview", activeProjectId, timeWindow);
  const trafficSeries = useMemo(
    () => live ? liveThroughput.series : buildTrafficSeries(events, timeWindow, currentTime),
    [timeWindow, events, live, liveThroughput.series, currentTime],
  );
  const trafficStatus = live ? liveThroughput.message : "";

  const maxTrafficVal = Math.max(
    ...trafficSeries.map((d) => d.delivered + d.retried + d.failed),
    1,
  );

  const workspaceWideNavs = new Set([
    "projects",
    "workspace",
    "billing",
    "support",
    "account",
  ]);
  const showNoProjectEmptyState =
    !hasProjects &&
    !workspaceWideNavs.has(activeNav);

  return <DashboardView dashboard={{
    supportSession,
    testing: managedTesting ? testing : null,
    previewProviders,
    envScopedEvents,
    selectedEvent,
    filteredEvents,
    dlqEvents,
    replayAccess,
    autoReplayEnabledCount,
    filteredSources,
    totalSourcePages,
    paginatedSources,
    sourceProviderCounts,
    transformedOutputPreview,
    handlePurchaseFlexCredits,
    handleSaveProfileName,
    handleRequestEmailChange,
    handleVerifyNewEmail,
    handleRevokeSession,
    handleConfirmDeleteAccount,
    accountBusy,
    liveAccount,
    handleDispatchTestWebhook,
    handleReplayEvent,
    handleBulkReplay,
    handleSimulateRecovery,
    canLiveReplay, canLiveBulk, eligibleIds, bulkCount, pendingBulkRetry, acceptedBulkCount, acceptedTrackingUnavailable, bulkReplayReceipts, clearBulkResult,
    canDestination,
    handleToggleEndpoint,
    handleUpdateEndpointAutoReplay,
    handleRotateEndpointSecret,
    handleRevealEndpointSecret, handleCopyEndpointSecret, hideEndpointSecret,
    secretAction, rotationUnconfirmed, secretReauthRequired,
    activeStepup, stepupCode, setStepupCode, stepupError, startStepup, submitStepup, closeStepup, liveDestinationBusy,
    handleCreateDestination,
    handleCreateProject,
    handleConfirmDeleteProject,
    liveSourceBusy,
    canRenameSource,
    handleCreateSource,
    saveResourceEdit,
    confirmResourceDeletion,
    handlePopulateScaleSources,
    billingReturn,
    clearBillingReturn,
    activeEnvironment,
    setActiveEnvironment,
    activeNav,
    sectionId,
    setActiveNav,
    live,
    authenticated,
    activeProject,
    canCreateLive,
    allowance,
    allowanceStale,
    currentPlanId,
    flexPurchasedBalance,
    accountUsage,
    currentPlan,
    effectiveQuotaLimit,
    flexCreditAmount,
    validFlexAmount,
    flexComputedPrice,
    triggerToast,
    copyToClipboard,
    handleProbeEndpointReadiness,
    handleExportLogs,
    navSections,
    trafficSeries,
    trafficStatus,
    maxTrafficVal,
    showNoProjectEmptyState,
    liveInventory,
    projectSaving,
    mobileNavOpen,
    setMobileNavOpen,
    probingRoute,
    storageError,
    isSandboxEnv,
    setUserAccount,
    userAccount,
    profileNameInput,
    setProfileNameInput,
    newEmailInput,
    setNewEmailInput,
    emailVerifyCode,
    setEmailVerifyCode,
    previewEmailChallenge,
    setPreviewEmailChallenge,
    showDeleteAccountModal,
    setShowDeleteAccountModal,
    deleteAccountConfirmText,
    setDeleteAccountConfirmText,
    setAccountDeletedScreen,
    accountDeletedScreen,
    workspaceDisplayName,
    activeWorkspaceTeamId: liveInventory.status === "ready" && ["owner", "admin"].includes(liveMembership?.role) ? liveMembership.account_id : null,
    canRenameWorkspace,
    workspaceSaving,
    handleSaveWorkspace,
    workspace,
    setWorkspace,
    workspaceNameInput,
    setWorkspaceNameInput,
    projects,
    setActiveProjectId,
    activeProjectId,
    showCreateProjectModal,
    setShowCreateProjectModal,
    newProjectName,
    setNewProjectName,
    projectToDelete,
    setProjectToDelete,
    deleteConfirmSlug,
    setDeleteConfirmSlug,
    scope,
    liveResources,
    deadLetterQueue,
    setSources,
    setConnections,
    connections,
    setLiveSecrets,
    endpoints,
    sources,
    issues,
    setIssues,
    alertChannels,
    setAlertChannels,
    supportTickets,
    setSupportTickets,
    events,
    setSelectedEventId,
    sourceQuery,
    setSourceQuery,
    sourceProviderFilter,
    setSourceProviderFilter,
    sourceStatusFilter,
    setSourceStatusFilter,
    sourceSortBy,
    setSourceSortBy,
    sourceViewMode,
    setSourceViewMode,
    sourcePage,
    setSourcePage,
    showAddSourceModal,
    setShowAddSourceModal,
    resourceEdit,
    setResourceEdit,
    resourceDelete,
    setResourceDelete,
    newSourceName,
    setNewSourceName,
    newSourceProvider,
    setNewSourceProvider,
    SOURCES_PER_PAGE,
    liveSearchState,
    setLogPage,
    setLogPageSize,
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
    logRange, setLogRange,
    logDestinationFilter,
    setLogDestinationFilter,
    ranges,
    timeWindow,
    setTimeWindow,
    liveStreamActive,
    setLiveStreamActive,
    deliveryStreamStatus,
    setTestDestId,
    testDestId,
    testSource,
    setTestSource,
    testEventType,
    setTestEventType,
    testSimulateStatus,
    setTestSimulateStatus,
    testPayloadJson,
    setTestPayloadJson,
    transformInputJson,
    setTransformInputJson,
    transformEnvelopeMode,
    setTransformEnvelopeMode,
    transformTopicRename,
    setTransformTopicRename,
    portalSubscribedEvents,
    setPortalSubscribedEvents,
    portalMerchantUrl,
    setPortalMerchantUrl,
    portalTestReceipt,
    setPortalTestReceipt,
    revealedSecrets,
    setRevealedSecrets,
    copiedId,
    showAddDestModal,
    setShowAddDestModal,
    newDestName,
    setNewDestName,
    newDestUrl,
    setNewDestUrl,
    newDestAutoReplayEnabled,
    setNewDestAutoReplayEnabled,
    newDestAutoReplayMode,
    setNewDestAutoReplayMode,
    newDestAutoReplayMaxAttempts,
    setNewDestAutoReplayMaxAttempts,
    teamMembers,
    setTeamMembers,
    inviteEmail,
    setInviteEmail,
    inviteRole,
    setInviteRole,
    memberToRemove,
    setMemberToRemove,
    apiKeys,
    setApiKeys,
    projectInventory,
    mfaEnabled,
    setMfaEnabled,
    ssrfProtection,
    setSsrfProtection,
    payloadRedaction,
    setPayloadRedaction,
    setCurrentPlanId,
    flexCreditsChoice,
    setFlexCreditsChoice,
    billingRecords,
    supportPrompt,
    setSupportPrompt,
    supportReply,
    setSupportReply,
    toast,
    setToast,
  }} />;
}
