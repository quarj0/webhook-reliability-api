/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
"use client";

import { useRef } from "react";
import { CheckCircle2, FolderKanban, LogOut, Menu, Plus, Search, Send, X } from "lucide-react";
import { LogoutButton } from "../logout-button";
import { INITIAL_USER_ACCOUNT } from "./dashboard-preview-data";
import dynamic from "next/dynamic";
import { pageTitles } from "./dashboard-navigation";
import { DashboardSidebar } from "./dashboard-sidebar";
import { DeliveryOverviewSection } from "./delivery-overview-section";
import { SearchableLogsSection } from "./searchable-logs-section";
import { DeadLetterQueueSection } from "./dead-letter-queue-section";
import { LiveTestStudio } from "./live-test-studio";
import { TestStudioSection } from "./test-studio-section";
import { SourcesSection } from "./sources-section";
import { DestinationsSection } from "./destinations-section";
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

const DashboardSupport = dynamic(() => import("./dashboard-support-section").then(module => module.DashboardSupportSection), {
  ssr: false,
  loading: () => <p role="status" className="text-xs text-zinc-400">Loading account support…</p>,
});

export function DashboardView({ dashboard }: DashboardViewProps) {
  // A paid delivery can be accepted even when its HTTP confirmation is lost.
  // Keep the pending identity above the section that is unmounted by navigation.
  const destinationTestRequestIds = useRef(new Map<string, string>());
  const {
    testing,
    sourceCatalog,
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
    canLiveReplay, canLiveBulk, bulkCount, pendingBulkRetry, bulkReplayReceipts, clearBulkResult,
    canDestination,
    handleToggleEndpoint,
    handleUpdateEndpointAutoReplay,
    handleRotateEndpointSecret,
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
    setActiveNav,
    live,
    authenticated,
    activeProject,
    canCreateLive,
    allowance,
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

  return (
    <PlanUpgradeProvider live={live} testing={isSandboxEnv && !testing} plan={currentPlanId}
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
                          ? String(sources.length)
                          : null,
                })),
              }))
            : navSections
        }
        live={live || Boolean(testing)}
        allowance={testing ? null : allowance}
        allowancePhase={testing ? "unavailable" : liveResources.usagePhase}
        activeNav={activeNav}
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
        <header className="hs-dashboard-toolbar border-b border-zinc-800/90 bg-[#09090b]/95 backdrop-blur sticky top-0 z-20 shrink-0">
          <div className="hs-toolbar-context">
            <button
              type="button"
              onClick={() => setMobileNavOpen(true)}
              className="hs-toolbar-control hs-toolbar-menu lg:hidden rounded-lg bg-[#111113] hover:bg-zinc-900 border border-zinc-800 text-zinc-200 cursor-pointer"
              aria-label="Open navigation menu"
            >
              <Menu className="w-4 h-4" aria-hidden="true" />
            </button>
            <div className="hs-toolbar-heading">
              <h1 className="text-sm sm:text-base font-semibold tracking-tight text-zinc-100 truncate" title={pageTitles[activeNav]}>
                {pageTitles[activeNav]}
              </h1>
              <span
                className={`hs-toolbar-project font-mono ${activeProject ? "text-zinc-400" : "text-amber-300"}`}
                title={testing ? testing.project?.name ?? "No active project" : activeProject?.slug ?? "No active project"}
              >
                {testing ? testing.project?.name ?? "No active project" : activeProject?.slug ?? "No active project"}
              </span>
            </div>
            <button
              type="button"
              onClick={() => setMobileNavOpen(true)}
              aria-label={`Open navigation menu for ${activeEnvironment}`}
              className={`hs-toolbar-control hs-toolbar-mode lg:hidden rounded-md text-[11px] font-mono border cursor-pointer ${
                activeEnvironment === "Production"
                  ? "bg-emerald-500/12 text-emerald-300 border-emerald-500/25"
                  : "bg-amber-500/12 text-amber-300 border-amber-500/25"
              }`}
            >
              <span
                aria-hidden="true"
                className={`w-1.5 h-1.5 rounded-full ${
                  activeEnvironment === "Production" ? "bg-emerald-400" : "bg-amber-400"
                }`}
              />
              {activeEnvironment === "Production" ? "Prod" : "Test"}
            </button>
          </div>

          <div className="hs-toolbar-actions">
            <button
              type="button"
              onClick={() => setActiveNav("logs")}
              aria-label="Search event logs"
              title="Search event logs"
              className="hs-toolbar-control rounded-lg bg-[#111113] hover:bg-zinc-900 border border-zinc-800 text-xs text-zinc-400 transition-colors cursor-pointer"
            >
              <Search className="w-4 h-4 text-zinc-400" aria-hidden="true" />
              <span className="hs-toolbar-wide-label">Search event logs…</span>
              <kbd aria-hidden="true" className="hs-toolbar-wide-label text-[10px] font-mono px-1.5 bg-zinc-900 border border-zinc-700 rounded text-zinc-400">/</kbd>
            </button>

            <button
              type="button"
              onClick={() => setActiveNav("test-studio")}
              aria-label="Send Test Event"
              title="Send Test Event"
              className="hs-toolbar-control rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white shadow-sm shadow-indigo-500/20 transition-colors cursor-pointer"
            >
              <Send className="w-4 h-4" aria-hidden="true" />
              <span className="hs-toolbar-send-label">Send Test Event</span>
            </button>

            <LogoutButton
              authenticated={authenticated}
              iconOnly
              className="hs-toolbar-control rounded-lg bg-[#111113] hover:bg-zinc-900 border border-zinc-800 text-zinc-300 cursor-pointer disabled:opacity-60"
            />
          </div>
        </header>

        {/* Toast Notification */}
        {toast && (
          <div className="hs-dashboard-toast fixed bottom-5 right-5 z-50 max-w-sm bg-[#141417] border border-zinc-700/90 shadow-2xl rounded-xl p-3.5 flex items-start gap-3">
            <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
            <div className="text-xs">
              <p className="font-semibold text-zinc-100">{toast.title}</p>
              <p className="text-zinc-400 mt-0.5 leading-relaxed">
                {toast.message}
              </p>
            </div>
            <button
              onClick={() => setToast(null)}
              className="text-zinc-500 hover:text-zinc-300 cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}

        {/* =================================================================== */}
        {/* MAIN VIEWPORT                                                       */}
        {/* =================================================================== */}
        <main className="flex-1 p-4 sm:p-6 max-w-7xl w-full mx-auto space-y-6">
          {(live || (testing && ['workspace','support'].includes(activeNav))) && activeNav !== 'account' &&
            (liveInventory.status !== "ready" ? (
              <div
                role="status"
                className="rounded-xl border border-zinc-800 p-5 text-sm text-zinc-300"
              >
                {liveInventory.status === "loading" ? (
                  "Loading workspace and projects…"
                ) : (
                  <>
                    {liveInventory.error}{" "}
                    <button
                      className="underline text-indigo-300"
                      onClick={liveInventory.refresh}
                    >
                      Retry
                    </button>
                  </>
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
                    deliveryProjectId={live && !testing ? activeProjectId : null}
                    deliveryInTesting={!!testing}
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
            <DashboardSupport accountId={userAccount.id} />}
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

              {live && !showNoProjectEmptyState && liveResources.firstRead &&
                <p role="status" className="rounded-xl border border-zinc-800 p-4 text-xs text-zinc-400">Loading project data…</p>}
              {live && !showNoProjectEmptyState && (liveResources.missingPrimary || (liveResources.failed && !liveResources.loading)) &&
                <p role="status" className="rounded-xl border border-zinc-800 p-4 text-xs text-zinc-300">
                  {liveResources.missingPrimary ? "Project data is temporarily unavailable." : "Some project data could not be refreshed."}{" "}
                  <button type="button" className="underline" onClick={liveResources.refresh}>Retry</button>
                </p>}
              <fieldset
                className={live && (liveResources.firstRead || liveResources.missingPrimary) ? "hidden" : "contents"}
                disabled={
                  live &&
                  ![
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
                {/* 1. OVERVIEW VIEW */}
                {!showNoProjectEmptyState && activeNav === "overview" && (
                  <DeliveryOverviewSection
                    dlqEvents={dlqEvents}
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
                    onToggleEndpoint={handleToggleEndpoint}
                    onOpenAddDestModal={() => {
                      if (live) setActiveNav("destinations");
                      setShowAddDestModal(true);
                    }}
                    onSelectEvent={setSelectedEventId}
                    onNavigate={setActiveNav}
                    isSandboxEnv={isSandboxEnv}
                    liveMetrics={
                      live
                        ? (liveResources.overview?.metrics ?? null)
                        : undefined
                    }
                    canCreateDestination={canDestination("create")}
                    canEditDestination={canDestination("edit")}
                  />
                )}

                {live && !showNoProjectEmptyState && ["logs", "dlq"].includes(activeNav) &&
                  !liveResources.loading && liveResources.projectId === activeProjectId &&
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
                    dlqEvents={dlqEvents}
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
                    pendingBulkRetry={pendingBulkRetry} bulkReplayReceipts={bulkReplayReceipts}
                    clearBulkResult={clearBulkResult}
                    liveResources={liveResources}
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
                    sourceCatalog={sourceCatalog}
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
                {!showNoProjectEmptyState && activeNav === "destinations" && (
                  <DestinationsSection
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
                    handleUpdateEndpointAutoReplay={
                      handleUpdateEndpointAutoReplay
                    }
                  />
                )}

                {/* Source connection rules and routing preview */}
                {!showNoProjectEmptyState && activeNav === "routing" && (
                  <RoutingSection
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
                  <CustomerPortalSection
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
                  <ProductionAlerts key={activeProjectId} project={activeProjectId}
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
                  <ProductionBilling
                    key={billingReturn?.project ?? activeProjectId}
                    projectId={billingReturn?.project ?? activeProjectId}
                    project={liveInventory.projects.find(p => p.id === (billingReturn?.project ?? activeProjectId))}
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
