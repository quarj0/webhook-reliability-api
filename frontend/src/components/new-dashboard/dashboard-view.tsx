/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
"use client";

import { OverviewAnalytics } from "../dashboard-analytics/advanced-analytics-page";
import { useRef } from "react";
import { FolderKanban, LogOut, Plus } from "lucide-react";
import { DashboardToast } from "../dashboard-toast";
import { DashboardHeader } from "../dashboard-preintegration/dashboard-header";
import { INITIAL_USER_ACCOUNT } from "./dashboard-preview-data";

import { productionSection } from "./production-sections";
import { pageTitles } from "./dashboard-navigation";
import { DashboardSidebar } from "./dashboard-sidebar";
import { DeliveryOverviewSection } from "./delivery-overview-section";
import { SearchableLogsSection } from "./searchable-logs-section";
import { DeadLetterQueueSection } from "./dead-letter-queue-section";
import { LiveTestStudio } from "./live-test-studio";
import { TestStudioSection } from "./test-studio-section";
import { SourcesSection } from "./sources-section";
import { DestinationsSection } from "./destinations-section";
import { DestinationSecretStepupDialog } from "./destination-secret-stepup-dialog";
import { RoutingSection } from "./routing-section";
import { CustomerPortalSection } from "./customer-portal-section";
import { AlertsSection } from "./alerts-section";
import { ProductionAlerts } from "./production-alerts";
import { SupportSection } from "./support-section";
import { ProjectsSection } from "./projects-section";
import { WorkspaceTeamSection } from "./workspace-team-section";
import { SecuritySection } from "./security-section";
import { BillingSection } from "./billing-section";
import { ProductionBilling } from "./production-billing";
import { AccountSection } from "./account-section";
import { DashboardOverlays } from "./dashboard-overlays";
import { ManagedTestingContent } from "./managed-testing";
import { PlanUpgradeProvider } from "./plan-upgrade";
import { replayReadinessMessage } from "@/lib/dashboard-manual-replay";
import { FLEX_PACKS } from "@/lib/billing-catalog";

type DashboardViewProps = { dashboard: Record<string, unknown> };

export function DashboardView({ dashboard }: DashboardViewProps) {
  // A paid delivery can be accepted even when its HTTP confirmation is lost.
  // Keep the pending identity above the section that is unmounted by navigation.
  const destinationTestRequestIds = useRef(new Map<string, string>());
  const overviewCopyTrigger = useRef<{id:string;element:HTMLButtonElement}|null>(null);
  const {
    testing,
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
    supportSession, activeNav, sectionId,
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
    activeWorkspaceTeamId,
    canRenameWorkspace,
    workspaceSaving,
    handleSaveWorkspace,
    workspace,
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
  } = dashboard;
  // Full-screen terminal confirmation if user permanently deleted their account
  if (accountDeletedScreen) {
    return (
      <div
        data-dashboard-preview
        className="hs-dashboard min-h-screen bg-[#09090b] text-zinc-100 flex items-center justify-center p-6 font-sans"
      >
        <div className="max-w-md w-full rounded-2xl bg-[#111113] border border-zinc-800 p-8 text-center space-y-5">
          <div className="w-12 h-12 rounded-2xl bg-rose-500/15 border border-rose-500/30 flex items-center justify-center mx-auto text-rose-400">
            <LogOut className="w-6 h-6" />
          </div>
          <div className="space-y-2">
            <span className="px-2.5 py-0.5 rounded-full bg-zinc-900 border border-zinc-800 font-mono text-[11px] text-zinc-400">
              Account Terminated
            </span>
            <h1 className="text-lg font-semibold text-zinc-100">
              Preview account deleted
            </h1>
            <p className="text-xs text-zinc-400 leading-relaxed">
              The account settings and owned project configurations have been
              removed from this environment's local preview. The other
              environment has not been changed.
            </p>
          </div>
          <button
            type="button"
            onClick={() => {
              setUserAccount(
                isSandboxEnv
                  ? INITIAL_USER_ACCOUNT
                  : {
                      id: "preview_account",
                      fullName: "Preview account",
                      email: "preview@example.invalid",
                      pendingEmail: "",
                      authProvider: "Not connected",
                      createdAt: "—",
                      activeSessions: [],
                    },
              );
              setProfileNameInput(
                isSandboxEnv
                  ? INITIAL_USER_ACCOUNT.fullName
                  : "Preview account",
              );
              setDeleteAccountConfirmText("");
              setAccountDeletedScreen(false);
              setActiveNav("overview");
            }}
            className="w-full py-2.5 rounded-xl bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-xs font-mono text-zinc-200 cursor-pointer"
          >
            Start New Preview Session
          </button>
          <button
            type="button"
            className="w-full py-2.5 rounded-xl border border-zinc-800 text-xs text-zinc-300"
            onClick={() => {
              setActiveNav("overview");
              setActiveEnvironment(isSandboxEnv ? "Production" : "Testing");
            }}
          >
            Switch to {isSandboxEnv ? "Production" : "Testing"}
          </button>
        </div>
      </div>
    );
  }

  const reportProject = live && liveInventory.status === "ready"
    ? liveInventory.projects.find(p => p.id === activeProjectId) : null;
  const reportPlan = reportProject?.planFeatures;
  return (
    <PlanUpgradeProvider live={live} testing={isSandboxEnv && !testing} plan={live && activeProject?.planFeatures?.plan === "custom" ? "custom" : currentPlanId}
      features={liveInventory.status === "ready" ? liveInventory.projects.find(p => p.id === activeProjectId)?.planFeatures : null}
      role={liveInventory.status === "ready" ? liveInventory.projects.find(p => p.id === activeProjectId)?.role : undefined}
      onBilling={() => setActiveNav("billing")}>
    <div
      data-dashboard-preview
      className="hs-dashboard min-h-screen lg:h-screen lg:overflow-hidden bg-[#09090b] text-zinc-100 flex flex-col lg:flex-row font-sans selection:bg-indigo-500/30 selection:text-indigo-200"
    >
      {/* MODULAR LEFT SIDEBAR */}
      <DashboardSidebar
        workspaceDisplayName={testing ? testing.workspace?.account_name ?? "Workspace" : workspaceDisplayName}
        currentPlan={testing ? { id: "testing", name: "Testing" } : currentPlan}
        effectiveQuotaLimit={testing ? 0 : effectiveQuotaLimit}
        accountUsage={testing ? 0 : accountUsage}
        projects={testing ? testing.projects : projectInventory}
        activeProjectId={testing ? testing.project?.id ?? "" : activeProjectId}
        onSelectProject={testing ? testing.select : setActiveProjectId}
        activeEnvironment={activeEnvironment}
        onSelectEnvironment={(nextEnv) => {
          setSelectedEventId(null);
          setRevealedSecrets({});
          setActiveEnvironment(nextEnv);
        }}
        navSections={
          (live || testing)
            ? navSections.map((group) => ({
                ...group,
                items: group.items.map((item) => ({
                  ...item,
                  badge:
                    item.id === "projects"
                      ? (testing ? testing.status === "ready" : liveInventory.status === "ready")
                        ? String(testing ? testing.projects.length : projects.length)
                        : null
                      : !testing && item.id === "logs" && liveResources.eventCount !== null
                        ? String(liveResources.eventCount)
                        : !testing && item.id === "sources" && liveResources.sourcesConfirmed
                          ? String(liveResources.sourcePagination?.count ?? sources.length)
                          : null,
                })),
              }))
            : navSections
        }
        live={live || Boolean(testing)}
        inventoryPhase={testing ? (testing.status === "ready" ? "ready" : testing.status === "loading" ? "loading" : "unavailable") : liveInventory.status === "ready" ? "ready" : liveInventory.status === "loading" ? "loading" : "unavailable"}
        allowance={testing ? null : allowance}
        allowanceStale={!testing && allowanceStale}
        allowancePhase={live && liveInventory.status === "loading" ? "loading" : testing || !activeProjectId ? "unavailable" : liveResources.usagePhase}
        activeNav={sectionId}
        onSelectNav={setActiveNav}
        mobileOpen={mobileNavOpen}
        onCloseMobile={() => setMobileNavOpen(false)}
        userAccount={userAccount}
      />

      {/* ===================================================================== */}
      {/* MAIN CONTENT SHELL (Independent Scroll Viewport)                      */}
      {/* ===================================================================== */}
      <div className="flex-1 flex flex-col min-w-0 lg:h-screen lg:overflow-y-auto overscroll-contain">
        {/* Top Bar */}
        <DashboardHeader title={productionSection(sectionId)?.title ?? pageTitles[activeNav]} activeEnvironment={activeEnvironment}
          activeProject={testing ? testing.project : activeProject} setMobileNavOpen={setMobileNavOpen}
          projectLoading={live && liveInventory.status === "loading"}
          setActiveNav={setActiveNav} authenticated={authenticated} />

        {/* Toast Notification */}
        <DashboardToast toast={toast} onDismiss={() => setToast(null)} />

        {/* =================================================================== */}
        {/* MAIN VIEWPORT                                                       */}
        {/* =================================================================== */}
        <main className="flex-1 p-4 sm:p-6 max-w-7xl w-full mx-auto space-y-6">
          {(live || (testing && ['workspace','support'].includes(activeNav))) && activeNav !== 'account' &&
            (liveInventory.status !== "ready" ? (
              <div
                role="status"
                aria-label={liveInventory.status === "loading" ? "Loading workspace and projects" : "Workspace unavailable"}
                className={liveInventory.status === "loading" ? "contents" : "rounded-xl border border-zinc-800 p-5"}
              >
                {liveInventory.status === "loading" ? (
                  <div aria-hidden="true" className="space-y-6 motion-safe:animate-pulse">
                    <div className={activeNav==="overview" ? "grid grid-cols-2 xl:grid-cols-4 gap-4" : "flex justify-between"}>
                      {Array.from({length:activeNav==="overview"?4:2},(_,i)=>
                        <div key={i} className={activeNav==="overview" ? "h-28 rounded-xl border border-zinc-800 bg-[#111113]" : "h-9 w-1/4 rounded-lg bg-zinc-900"}/>)}
                    </div>
                    <div className="rounded-xl border border-zinc-800 bg-[#111113] divide-y divide-zinc-800">
                      {Array.from({length:6},(_,i)=><div key={i} className="flex justify-between p-5">
                        <div className="h-3 w-1/3 rounded bg-zinc-800"/>
                        <div className="h-3 w-1/6 rounded bg-zinc-800"/>
                      </div>)}
                    </div>
                  </div>
                ) : (
                  <p className="text-sm text-zinc-300">
                    {liveInventory.error}{" "}
                    <button
                      className="underline text-indigo-300"
                      onClick={liveInventory.refresh}
                    >
                      Retry
                    </button>
                  </p>
                )}
              </div>
            ) : null)}
          {authenticated && liveInventory.status === "ready" && liveInventory.error &&
            <p role="status" className="rounded-xl border border-zinc-800 p-4 text-xs text-zinc-300">
              Workspace information could not be refreshed.{" "}
              <button type="button" className="underline" onClick={liveInventory.refresh}>Retry</button>
            </p>}
                {/* Workspace profile and team management */}
                {activeNav === "workspace" && (!authenticated || liveInventory.status === "ready") && (
                  <WorkspaceTeamSection
                    key={activeWorkspaceTeamId ?? "workspace"}
                    inventory={liveInventory}
                    onWorkspaceChanged={liveInventory.refresh}
                    workspaceNameInput={workspaceNameInput}
                    setWorkspaceNameInput={setWorkspaceNameInput}
                    triggerToast={triggerToast}
                    activeWorkspaceTeamId={activeWorkspaceTeamId}
                    onSaveWorkspace={handleSaveWorkspace}
                    canRenameWorkspace={canRenameWorkspace}
                    workspaceSaving={workspaceSaving}
                    live={authenticated}
                    workspace={workspace}
                    inviteEmail={inviteEmail}
                    setInviteEmail={setInviteEmail}
                    userAccount={userAccount}
                    teamMembers={teamMembers}
                    setTeamMembers={setTeamMembers}
                    inviteRole={inviteRole}
                    setInviteRole={setInviteRole}
                    setMemberToRemove={setMemberToRemove}
                  />
                )}

          {authenticated && activeNav === "support" && liveInventory.status === "ready" &&
            <SupportSection navigate={setActiveNav} session={supportSession} actor={userAccount.id} key={userAccount.id+":"+activeProjectId} live activeProjectId={live ? activeProjectId : undefined} activeEnvironment={activeEnvironment}
              selectProject={live ? setActiveProjectId : undefined} projects={liveInventory.projects} />}
          {testing && activeNav === "alerts" && <section className="rounded-xl border border-zinc-800 bg-[#111113] p-4 space-y-2">
            <h2 className="text-sm font-semibold text-zinc-100">Alerts in Testing</h2>
            <p className="text-xs text-zinc-400">Testing does not send notifications. No Production recipients or delivery issues are copied here.</p>
            <a className="text-xs text-indigo-300 underline" href="/dashboard?mode=production&section=alerts">Open Production Alerts</a>
          </section>}
          {testing && activeNav !== "account" && activeNav !== "workspace" && activeNav !== "alerts" && activeNav !== "support" && <ManagedTestingContent
            state={testing} nav={activeNav} navTitle={pageTitles[activeNav]}
            inventoryLoading={liveInventory.status === "loading"} onNavigate={setActiveNav}
          />}
          {(!testing || activeNav === "account") &&
            (!live || activeNav === 'account' || liveInventory.status === "ready") && (
            <>
              {storageError && (
                <p
                  role="alert"
                  className="p-3 rounded-xl border border-rose-500/30 text-rose-300 text-xs"
                >
                  Browser storage is unavailable. Recent changes may not survive
                  a reload.
                </p>
              )}
              {/* ZERO-PROJECT WORKSPACE EMPTY STATE */}
              {showNoProjectEmptyState && (
                <div className="rounded-2xl bg-[#111113] border border-zinc-800/90 p-8 sm:p-12 text-center max-w-2xl mx-auto my-8 space-y-5">
                  <div className="w-12 h-12 rounded-2xl bg-indigo-500/15 border border-indigo-500/30 flex items-center justify-center mx-auto text-indigo-400">
                    <FolderKanban className="w-6 h-6" />
                  </div>
                  <div className="space-y-2">
                    <span className="px-2.5 py-0.5 rounded-full bg-zinc-900 border border-zinc-800 font-mono text-[11px] text-zinc-400">
                      Workspace Ready • 0 Active Projects
                    </span>
                    <h2 className="text-lg sm:text-xl font-semibold text-zinc-100">
                      Create your first project to start routing webhooks
                    </h2>
                    <p className="text-xs sm:text-sm text-zinc-400 leading-relaxed max-w-lg mx-auto">
                      Projects isolate your inbound ingestion URLs, outbound
                      destination endpoints, HMAC signing secrets, and
                      searchable event logs.
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center justify-center gap-3 pt-2">
                    <button
                      type="button"
                      disabled={live && !canCreateLive}
                      onClick={() => setShowCreateProjectModal(true)}
                      className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white shadow-sm shadow-indigo-500/20 cursor-pointer"
                    >
                      <Plus className="w-4 h-4" />
                      Create First Project
                    </button>
                    <button
                      type="button"
                      onClick={() => setActiveNav("projects")}
                      className="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-xl bg-zinc-900 hover:bg-zinc-800 border border-zinc-800 text-xs text-zinc-300 cursor-pointer"
                    >
                      Open Projects Settings
                    </button>
                  </div>
                </div>
              )}

              {live && !showNoProjectEmptyState && (liveResources.missingPrimary || (liveResources.failed && !liveResources.loading)) &&
                <p role="status" className="rounded-xl border border-zinc-800 p-4 text-xs text-zinc-300">
                  {liveResources.missingPrimary ? "Project data is temporarily unavailable." : "Some project data could not be refreshed."}{" "}
                  <button type="button" className="underline" onClick={liveResources.refresh}>Retry</button>
                </p>}
              <fieldset
                className="contents"
                disabled={
                  live &&
                  ![
                    "support",
                    "alerts",
                    "overview",
                    "projects",
                    "security",
                    "destinations",
                    "sources",
                    "routing",
                    "logs",
                    "dlq",
                    "portal",
                    "account",
                    "billing",
                    "workspace",
                    "test-studio",
                  ].includes(activeNav)
                }
              >
                {live && !showNoProjectEmptyState && sectionId === "replays" && (
                  <div className="flex flex-wrap items-center gap-3 rounded-xl border border-zinc-800 p-4 text-xs text-zinc-300">
                    <span>Retry failed deliveries below or inspect individual events before replaying them.</span>
                    <button className="text-indigo-300 underline" onClick={() => setActiveNav("logs")}>Inspect deliveries</button>
                    <button className="text-indigo-300 underline" onClick={() => setActiveNav("destinations")}>Manage automatic replay</button>
                  </div>
                )}
                {!showNoProjectEmptyState && activeNav === "overview" && (<>
                  {live && activeStepup && <DestinationSecretStepupDialog
                    pending={activeStepup} code={stepupCode} setCode={setStepupCode}
                    error={stepupError} start={startStepup} submit={submitStepup}
                    close={closeStepup} busy={liveDestinationBusy}
                    returnFocus={overviewCopyTrigger.current?.id===activeStepup.id ? overviewCopyTrigger.current.element : null}/>}
                  {live && secretReauthRequired && <div role="status" className="rounded-lg border border-zinc-800 p-3 text-xs text-zinc-300">
                    Sign in again to verify sensitive signing-secret actions. <a className="underline text-indigo-400" href={"/login?next=" + encodeURIComponent("/dashboard?mode=production&section=destinations&destination_project=" + activeProjectId)}>Sign in again</a>
                  </div>}
                  <DeliveryOverviewSection
                    dlqEvents={dlqEvents}
                    ranges={ranges}
                    timeWindow={timeWindow}
                    setTimeWindow={setTimeWindow}
                    trafficSeries={trafficSeries}
                    trafficStatus={trafficStatus}
                    maxTrafficVal={maxTrafficVal}
                    endpoints={endpoints}
                    events={envScopedEvents}
                    destinationPhase={live ? liveResources.destinationPhase : undefined}
                    historyPhase={live ? liveResources.historyPhase : undefined}
                    liveStreamActive={liveStreamActive}
                    deliveryStreamStatus={live ? deliveryStreamStatus : undefined}
                    setLiveStreamActive={setLiveStreamActive}
                    copiedId={copiedId}
                    onCopySecret={copyToClipboard}
                    live={live}
                    canCopyLiveSecret={canDestination("reveal")}
                    onCopyLiveSecret={(id,element)=>{overviewCopyTrigger.current={id,element};void handleCopyEndpointSecret(id);}}
                    secretAction={secretAction}
                    onToggleEndpoint={handleToggleEndpoint}
                    onOpenAddDestModal={() => {
                      if (live) setActiveNav("destinations");
                      setShowAddDestModal(true);
                    }}
                    onSelectEvent={setSelectedEventId}
                    onNavigate={setActiveNav}
                    isSandboxEnv={isSandboxEnv}
                    metricsLoading={live && liveResources.firstRead}
                    actionableQueueCount={live ? deadLetterQueue.count : undefined}
                    liveMetrics={
                      live
                        ? (liveResources.overview?.metrics ?? null)
                        : undefined
                    }
                    canCreateDestination={canDestination("create")}
                    canEditDestination={canDestination("edit")}
                  />
                </>)}

                {activeNav === "overview" && !showNoProjectEmptyState &&
                  reportPlan?.included?.advanced_analytics === true && ["team", "custom"].includes(reportPlan.plan) && (
                    <OverviewAnalytics actor={liveInventory.account.id} window={timeWindow}
                      project={{ id: reportProject.id, accountId: reportProject.accountId, role: reportProject.role,
                        plan: reportPlan.plan, included: true }} />
                )}

                {live && !showNoProjectEmptyState && ["logs", "dlq"].includes(activeNav) &&
                  liveResources.replaySettled && liveResources.projectId === activeProjectId &&
                  (() => {
                    const message = replayReadinessMessage(
                      liveResources.replayCapabilities,
                      liveInventory.projects.find(p => p.id === activeProjectId)?.role,
                      activeNav === "dlq",
                    );
                    return message ? <p role="status" data-replay-readiness
                      className="rounded-xl bg-[#111113] border border-zinc-800 p-3 text-xs text-zinc-300">
                      {message}
                    </p> : null;
                  })()}

                {/* 2. SEARCHABLE LOGS VIEW */}
                {!showNoProjectEmptyState && activeNav === "logs" && (
                  <SearchableLogsSection
                    logRange={logRange} setLogRange={setLogRange}
                    logQuery={logQuery}
                    setLogQuery={setLogQuery}
                    logSearchScope={logSearchScope}
                    setLogSearchScope={setLogSearchScope}
                    logStatusFilter={logStatusFilter}
                    setLogStatusFilter={setLogStatusFilter}
                    logHttpClassFilter={logHttpClassFilter}
                    setLogHttpClassFilter={setLogHttpClassFilter}
                    logSourceFilter={logSourceFilter}
                    setLogSourceFilter={setLogSourceFilter}
                    logDestinationFilter={logDestinationFilter}
                    setLogDestinationFilter={setLogDestinationFilter}
                    endpoints={endpoints}
                    filteredEvents={filteredEvents}
                    liveSearchState={liveSearchState}
                    onLogPage={setLogPage}
                    onLogPageSize={setLogPageSize}
                    totalEventsCount={
                      live
                        ? (liveSearchState?.count ?? "—")
                        : envScopedEvents.length
                    }
                    historyDays={currentPlan.historyDays}
                    onExportLogs={handleExportLogs}
                    onSelectEvent={setSelectedEventId}
                    onReplayEvent={handleReplayEvent}
                    canLiveReplay={canLiveReplay}
                    live={live}
                    liveStreamActive={liveStreamActive}
                    deliveryStreamStatus={deliveryStreamStatus}
                    onToggleStream={() => setLiveStreamActive(v => !v)}
                  />
                )}

                {!showNoProjectEmptyState && activeNav === "dlq" && (
                  <DeadLetterQueueSection
                    key={JSON.stringify([activeProjectId,deadLetterQueue.page])}
                    eligibleIds={eligibleIds} dlqEvents={dlqEvents}
                    autoReplayEnabledCount={autoReplayEnabledCount}
                    endpoints={endpoints}
                    setActiveNav={setActiveNav}
                    handleBulkReplay={handleBulkReplay}
                    replayAccess={replayAccess}
                    isSandboxEnv={isSandboxEnv}
                    setSelectedEventId={setSelectedEventId}
                    live={live}
                    handleReplayEvent={handleReplayEvent}
                    canLiveReplay={canLiveReplay} canLiveBulk={canLiveBulk} bulkCount={bulkCount}
                    pendingBulkRetry={pendingBulkRetry} acceptedBulkCount={acceptedBulkCount} acceptedTrackingUnavailable={acceptedTrackingUnavailable} bulkReplayReceipts={bulkReplayReceipts}
                    clearBulkResult={clearBulkResult}
                    deadLetterQueue={deadLetterQueue}
                  />
                )}
                {!showNoProjectEmptyState && activeNav === "test-studio" && live && (
                  <LiveTestStudio
                    key={liveResources.scopeKey}
                    identity={liveResources.durableIdentity}
                    project={activeProjectId}
                    role={liveInventory.projects.find(p => p.id === activeProjectId)?.role ?? ""}
                    phase={liveResources.destinationPhase}
                    targets={endpoints}
                    available={liveResources.destinationCapabilities.testStudio === true}
                    canAdd={canDestination("create")}
                    onAdd={() => setShowAddDestModal(true)}
                    onSources={() => setActiveNav("sources")}
                    onAccepted={liveResources.refresh}
                    onInspect={eventId => {
                      setActiveNav("logs");
                      if (eventId) {
                        setLogQuery(eventId);
                        setSelectedEventId(eventId);
                      }
                    }}
                  />
                )}
                {!showNoProjectEmptyState && activeNav === "test-studio" && !live && (
                  <TestStudioSection
                    previewProviderGroups={previewProviders.groups}
                    isSandboxEnv={isSandboxEnv}
                    handleDispatchTestWebhook={handleDispatchTestWebhook}
                    endpoints={endpoints}
                    testDestId={testDestId}
                    setTestDestId={setTestDestId}
                    canDestination={canDestination}
                    setShowAddDestModal={setShowAddDestModal}
                    testSource={testSource}
                    setTestSource={setTestSource}
                    testEventType={testEventType}
                    setTestEventType={setTestEventType}
                    testSimulateStatus={testSimulateStatus}
                    setTestSimulateStatus={setTestSimulateStatus}
                    testPayloadJson={testPayloadJson}
                    setTestPayloadJson={setTestPayloadJson}
                  />
                )}
                {/* Inbound source inventory, filtering and connections */}
                {!showNoProjectEmptyState && activeNav === "sources" && (
                  <SourcesSection
                    key={scope}
                    activeProjectId={activeProjectId}
                    liveResources={liveResources}
                    previewProviders={previewProviders}
                    handlePopulateScaleSources={handlePopulateScaleSources}
                    isSandboxEnv={isSandboxEnv}
                    sources={sources}
                    live={live}
                    setShowAddSourceModal={setShowAddSourceModal}
                    sourceProviderCounts={sourceProviderCounts}
                    setSourceProviderFilter={setSourceProviderFilter}
                    setSourcePage={setSourcePage}
                    sourceProviderFilter={sourceProviderFilter}
                    sourceQuery={sourceQuery}
                    setSourceQuery={setSourceQuery}
                    sourceStatusFilter={sourceStatusFilter}
                    setSourceStatusFilter={setSourceStatusFilter}
                    sourceSortBy={sourceSortBy}
                    setSourceSortBy={setSourceSortBy}
                    sourceViewMode={sourceViewMode}
                    setSourceViewMode={setSourceViewMode}
                    paginatedSources={paginatedSources}
                    copyToClipboard={copyToClipboard}
                    copiedId={copiedId}
                    setSources={setSources}
                    canRenameSource={canRenameSource}
                    setResourceEdit={setResourceEdit}
                    setResourceDelete={setResourceDelete}
                    filteredSources={filteredSources}
                    SOURCES_PER_PAGE={SOURCES_PER_PAGE}
                    sourcePage={sourcePage}
                    totalSourcePages={totalSourcePages}
                    endpoints={endpoints}
                    connections={connections}
                    setConnections={setConnections}
                    scope={scope}
                  />
                )}

                {/* Destination inventory and replay policies */}
                {!showNoProjectEmptyState && activeNav === "destinations" && live && liveResources.destinationPhase === "loading" && (
                  <div role="status" aria-label="Loading destinations" className="h-52 rounded-xl border border-zinc-800 bg-[#111113] motion-safe:animate-pulse"/>
                )}
                {!showNoProjectEmptyState && activeNav === "destinations" && (!live || liveResources.destinationPhase === "ready") && (
                  <DestinationsSection
                    key={sectionId + activeProjectId} sectionId={sectionId}
                    testRequestIds={destinationTestRequestIds}
                    copyToClipboard={copyToClipboard}
                    copiedId={copiedId}
                    triggerToast={triggerToast}
                    currentPlan={currentPlan}
                    endpoints={endpoints}
                    canDestination={canDestination}
                    setShowAddDestModal={setShowAddDestModal}
                    isSandboxEnv={isSandboxEnv}
                    replayAccess={replayAccess}
                    setActiveNav={setActiveNav}
                    setTestDestId={setTestDestId}
                    setTestEventType={setTestEventType}
                    setResourceEdit={setResourceEdit}
                    setResourceDelete={setResourceDelete}
                    handleToggleEndpoint={handleToggleEndpoint}
                    handleSimulateRecovery={handleSimulateRecovery}
                    live={live}
                    revealedSecrets={revealedSecrets}
                    setLiveSecrets={setLiveSecrets}
                    activeProjectId={activeProjectId}
                    setRevealedSecrets={setRevealedSecrets}
                    handleRotateEndpointSecret={handleRotateEndpointSecret}
                    handleRevealEndpointSecret={handleRevealEndpointSecret}
                    handleCopyEndpointSecret={handleCopyEndpointSecret}
                    hideEndpointSecret={hideEndpointSecret}
                    secretAction={secretAction}
                    activeStepup={activeStepup}
                    stepupCode={stepupCode}
                    setStepupCode={setStepupCode}
                    stepupError={stepupError}
                    startStepup={startStepup}
                    submitStepup={submitStepup}
                    closeStepup={closeStepup}
                    liveDestinationBusy={liveDestinationBusy}
                    rotationUnconfirmed={rotationUnconfirmed}
                    secretReauthRequired={secretReauthRequired}
                    handleUpdateEndpointAutoReplay={
                      handleUpdateEndpointAutoReplay
                    }
                  />
                )}

                {/* Source connection rules and routing preview */}
                {!showNoProjectEmptyState && activeNav === "routing" && (
                  <RoutingSection
                    connectionsOnly={sectionId === "connections"}
                    live={live}
                    projectId={activeProjectId}
                    onRouteChange={liveResources.refresh}
                    sources={sources}
                    endpoints={endpoints}
                    connections={connections}
                    setConnections={setConnections}
                    scope={scope}
                    transformInputJson={transformInputJson}
                    setTransformInputJson={setTransformInputJson}
                    transformEnvelopeMode={transformEnvelopeMode}
                    setTransformEnvelopeMode={setTransformEnvelopeMode}
                    transformTopicRename={transformTopicRename}
                    setTransformTopicRename={setTransformTopicRename}
                    transformedOutputPreview={transformedOutputPreview}
                  />
                )}

                {/* Customer-facing webhook portal preview */}
                {!showNoProjectEmptyState && activeNav === "portal" && (
                  <CustomerPortalSection onBilling={() => setActiveNav("billing")}
                    key={activeProjectId} projectId={activeProjectId}
                    activeEnvironment={activeEnvironment}
                    setSelectedEventId={setSelectedEventId}
                    setRevealedSecrets={setRevealedSecrets}
                    setActiveEnvironment={setActiveEnvironment}
                    triggerToast={triggerToast}
                    handleProbeEndpointReadiness={handleProbeEndpointReadiness}
                    probingRoute={probingRoute}
                    isSandboxEnv={isSandboxEnv}
                    portalMerchantUrl={portalMerchantUrl}
                    portalSubscribedEvents={portalSubscribedEvents}
                    setPortalTestReceipt={setPortalTestReceipt}
                    portalTestReceipt={portalTestReceipt}
                    setPortalMerchantUrl={setPortalMerchantUrl}
                    setPortalSubscribedEvents={setPortalSubscribedEvents}
                  />
                )}

                {/* Delivery issues and alert channels */}
                {!showNoProjectEmptyState && activeNav === "alerts" && (live ? (
                  <ProductionAlerts endpoints={endpoints} key={activeProjectId} project={activeProjectId}
                    owner={liveInventory.projects.find(p => p.id === activeProjectId)?.role === "owner"} />
                ) : (
                  <AlertsSection
                    issues={issues}
                    setIssues={setIssues}
                    triggerToast={triggerToast}
                    scope={scope}
                    alertChannels={alertChannels}
                    setAlertChannels={setAlertChannels}
                    activeEnvironment={activeEnvironment}
                    currentPlanId={currentPlanId}
                  />
                ))}
                {/* Diagnostics and support tickets */}
                {!authenticated && activeNav === "support" && (
                  <SupportSection
                    supportReply={supportReply}
                    supportPrompt={supportPrompt}
                    setSupportPrompt={setSupportPrompt}
                    setSupportReply={setSupportReply}
                    activeProject={activeProject}
                    activeEnvironment={activeEnvironment}
                    events={events}
                    autoReplayEnabledCount={autoReplayEnabledCount}
                    endpoints={endpoints}
                    supportTickets={supportTickets}
                    setSupportTickets={setSupportTickets}
                    activeProjectId={activeProjectId}
                  />
                )}
                {/* Project inventory and selection */}
                {activeNav === "projects" && (
                  <ProjectsSection
                    copyToClipboard={copyToClipboard}
                    copiedId={copiedId}
                    currentPlan={currentPlan}
                    projects={projects}
                    live={live}
                    canCreateLive={canCreateLive}
                    setShowCreateProjectModal={setShowCreateProjectModal}
                    projectInventory={projectInventory}
                    activeProjectId={activeProjectId}
                    setActiveProjectId={setActiveProjectId}
                    setProjectToDelete={setProjectToDelete}
                    setDeleteConfirmSlug={setDeleteConfirmSlug}
                    liveInventory={liveInventory}
                  />
                )}

                {/* API keys, MFA and delivery hardening */}
                {!showNoProjectEmptyState && activeNav === "security" && (
                  <SecuritySection
                    authProvider={userAccount.authProvider}
                    live={live}
                    authenticated={authenticated}
                    scope={scope}
                    activeProjectId={activeProjectId}
                    activeEnvironment={activeEnvironment}
                    apiKeys={apiKeys}
                    setApiKeys={setApiKeys}
                    mfaEnabled={mfaEnabled}
                    setMfaEnabled={setMfaEnabled}
                    ssrfProtection={ssrfProtection}
                    setSsrfProtection={setSsrfProtection}
                    payloadRedaction={payloadRedaction}
                    setPayloadRedaction={setPayloadRedaction}
                  />
                )}

                {/* Plans, prepaid credits and payment history */}
                {activeNav === "billing" && (live ? (
                  liveInventory.status === "loading" ? <p role="status">Verifying your workspace and projects…</p>
                    : liveInventory.status !== "ready" ? <p role="status">Workspace billing is temporarily unavailable. <button type="button" className="text-indigo-300 underline" onClick={liveInventory.refresh}>Retry</button></p>
                    : <ProductionBilling
                      key={JSON.stringify([
                        liveInventory.account.id ?? liveInventory.account.email,
                        liveInventory.projects.find(p => p.id === (billingReturn?.project ?? activeProjectId))?.accountId,
                        liveInventory.projects.find(p => p.id === (billingReturn?.project ?? activeProjectId))?.role,
                        billingReturn?.project ?? activeProjectId,
                      ])}
                      projectId={billingReturn?.project ?? activeProjectId}
                      project={liveInventory.projects.find(p => p.id === (billingReturn?.project ?? activeProjectId))}
                      liveAllowance={(billingReturn?.project ?? activeProjectId) === activeProjectId ? allowance : undefined}
                      allowanceStale={allowanceStale}
                      reference={billingReturn?.reference ?? undefined}
                      returnMode={Boolean(billingReturn)}
                      onDismissReturn={clearBillingReturn}
                    />
                ) : (
                  <BillingSection
                    currentPlanId={currentPlanId}
                    flexPurchasedBalance={flexPurchasedBalance}
                    selectedFlexPackId={
                      FLEX_PACKS.find(
                        (pack) => pack.credits === Number(flexCreditsChoice),
                      )?.id ?? FLEX_PACKS[0].id
                    }
                    setSelectedFlexPackId={(packId) => {
                      const pack = FLEX_PACKS.find((item) => item.id === packId);
                      if (pack) setFlexCreditsChoice(pack.credits);
                    }}
                    handlePurchaseFlexCredits={handlePurchaseFlexCredits}
                    setCurrentPlanId={setCurrentPlanId}
                    triggerToast={triggerToast}
                    live={live}
                    billingRecords={billingRecords}
                  />
                ))}

                {/* Personal profile, email and session settings */}
                {activeNav === "account" && (
                  <AccountSection
                    handleSaveProfileName={handleSaveProfileName}
                    accountBusy={accountBusy}
                    liveAccount={liveAccount}
                    authenticated={authenticated}
                    profileNameInput={profileNameInput}
                    setProfileNameInput={setProfileNameInput}
                    userAccount={userAccount}
                    handleRequestEmailChange={handleRequestEmailChange}
                    newEmailInput={newEmailInput}
                    setNewEmailInput={setNewEmailInput}
                    previewEmailChallenge={previewEmailChallenge}
                    handleVerifyNewEmail={handleVerifyNewEmail}
                    setUserAccount={setUserAccount}
                    setPreviewEmailChallenge={setPreviewEmailChallenge}
                    setEmailVerifyCode={setEmailVerifyCode}
                    emailVerifyCode={emailVerifyCode}
                    handleRevokeSession={handleRevokeSession}
                    setDeleteAccountConfirmText={setDeleteAccountConfirmText}
                    setShowDeleteAccountModal={setShowDeleteAccountModal}
                  />
                )}
              </fieldset>
            </>
          )}
        </main>
      </div>

      {(!testing || activeNav === "account") && <DashboardOverlays
        startPolling={sectionId === "polling"}
        previewProviders={previewProviders}
        activeEnvironment={activeEnvironment}
        canCreateLive={canCreateLive}
        canDestination={canDestination}
        selectedEvent={selectedEvent}
        copiedId={copiedId}
        copyToClipboard={copyToClipboard}
        handleReplayEvent={handleReplayEvent}
        canLiveReplay={canLiveReplay}
        setSelectedEventId={setSelectedEventId}
        live={live}
        memberToRemove={memberToRemove}
        setMemberToRemove={setMemberToRemove}
        setTeamMembers={setTeamMembers}
        resourceEdit={resourceEdit}
        scope={scope}
        liveSourceBusy={liveSourceBusy}
        setResourceEdit={setResourceEdit}
        saveResourceEdit={saveResourceEdit}
        resourceDelete={resourceDelete}
        setResourceDelete={setResourceDelete}
        confirmResourceDeletion={confirmResourceDeletion}
        showAddSourceModal={showAddSourceModal}
        handleCreateSource={handleCreateSource}
        setShowAddSourceModal={setShowAddSourceModal}
        newSourceProvider={newSourceProvider}
        setNewSourceProvider={setNewSourceProvider}
        newSourceName={newSourceName}
        setNewSourceName={setNewSourceName}
        showAddDestModal={showAddDestModal}
        destinationCapacityFeature={isSandboxEnv && ["free","flex"].includes(currentPlan.id) && endpoints.length >= currentPlan.destinationLimit ? (currentPlan.id==="free"?"destination_capacity":"team_destination_capacity") : null}
        handleCreateDestination={handleCreateDestination}
        setShowAddDestModal={setShowAddDestModal}
        newDestName={newDestName}
        setNewDestName={setNewDestName}
        newDestUrl={newDestUrl}
        setNewDestUrl={setNewDestUrl}
        replayAccess={replayAccess}
        registrationRecovery={liveResources.registrationRecovery}
        newDestAutoReplayEnabled={newDestAutoReplayEnabled}
        setNewDestAutoReplayEnabled={setNewDestAutoReplayEnabled}
        newDestAutoReplayMode={newDestAutoReplayMode}
        setNewDestAutoReplayMode={setNewDestAutoReplayMode}
        newDestAutoReplayMaxAttempts={newDestAutoReplayMaxAttempts}
        setNewDestAutoReplayMaxAttempts={setNewDestAutoReplayMaxAttempts}
        showCreateProjectModal={showCreateProjectModal}
        handleCreateProject={handleCreateProject}
        projectSaving={projectSaving}
        setShowCreateProjectModal={setShowCreateProjectModal}
        newProjectName={newProjectName}
        setNewProjectName={setNewProjectName}
        showDeleteAccountModal={showDeleteAccountModal}
        handleConfirmDeleteAccount={handleConfirmDeleteAccount}
        accountBusy={accountBusy}
        authenticated={authenticated}
        setShowDeleteAccountModal={setShowDeleteAccountModal}
        deleteAccountConfirmText={deleteAccountConfirmText}
        setDeleteAccountConfirmText={setDeleteAccountConfirmText}
        userAccount={userAccount}
        projectToDelete={projectToDelete}
        setProjectToDelete={setProjectToDelete}
        handleConfirmDeleteProject={handleConfirmDeleteProject}
        deleteConfirmSlug={deleteConfirmSlug}
        setDeleteConfirmSlug={setDeleteConfirmSlug}
      />}
    </div>
    </PlanUpgradeProvider>
  );
}
