'use client';

import React from 'react';
import { timeFmt, numFmt } from './ops-format';
import { PREVIEW_EXPIRING, PREVIEW_POLLING } from './ops-preview-data';
import { VIEW_META } from './ops-primitives';
import { OpsAuditSection } from './ops-audit-section';
import { OpsBillingSection } from './ops-billing-section';
import { OpsDeliverySection } from './ops-delivery-section';
import { OpsIncidentsSection } from './ops-incidents-section';
import { OpsOverviewSection } from './ops-overview-section';
import { OpsSidebar } from './ops-sidebar';
import { OpsSupportInbox } from './ops-support-inbox';
import { OpsSystemSection } from './ops-system-section';
import { OpsTopbar } from './ops-topbar';
import { OpsWorkspacesSection } from './ops-workspaces-section';
import type { OpsDashboardProps } from './ops-types';
import { WorkspaceDetailDrawer } from './ops-workspace-drawer';
import { useOpsState } from './use-ops-state';

export function HookstrideOpsDashboard({
  operatorName = 'You (Ops)',
  initialView = 'overview',
  environmentLabel = 'Production',
  liveMode = false,
}: OpsDashboardProps) {
  const {
    view,
    setView,
    days,
    autoRefresh,
    setAutoRefresh,
    sidebarOpen,
    setSidebarOpen,
    snapshot,
    staleError,
    operations,
    refresh,
    exportCsv,
    navItems,
    globalHealthOk,
    activeIncidentCount,
    backupAgeMin,
    backupApproaching,
    attentionItems,
    openFailedCount,
    openSupportCount,
    handoffCount,
    flaggedRefundCount,
    maxAccepted,
    failedDeliveries,
    copiedId,
    handleCopyEventId,
    filteredWorkspaces,
    wsSearch,
    setWsSearch,
    wsPlan,
    setWsPlan,
    wsStatus,
    setWsStatus,
    setSelectedWsSlug,
    selectedWorkspace,
    refunds,
    refundNote,
    setRefundNote,
    confirmRefundRef,
    setConfirmRefundRef,
    handleRefundDecision,
    threads,
    setThreads,
    handleClaimThread,
    handleSendMessage,
    handleChangePriority,
    handleToggleResolve,
    incidents,
    maintenances,
    incTitle,
    setIncTitle,
    incComponent,
    setIncComponent,
    incSeverity,
    setIncSeverity,
    incMessage,
    setIncMessage,
    incUpdateDrafts,
    setIncUpdateDrafts,
    handleCreateIncident,
    handleAddIncidentUpdate,
    handleResolveIncident,
    mntTitle,
    setMntTitle,
    mntComponent,
    setMntComponent,
    mntStart,
    setMntStart,
    mntEnd,
    setMntEnd,
    mntError,
    setMntError,
    mntMessage,
    setMntMessage,
    handleCreateMaintenance,
    handleCompleteMaintenance,
    filteredAudit,
    auditSearch,
    setAuditSearch,
    auditCat,
    setAuditCat,
    handleToggleWsSuspend,
    handleGrantCredits,
    handleOverrideQuota,
    handleToggleDestPause,
  } = useOpsState({ operatorName, initialView, liveMode });

  return (
    <div className="flex min-h-screen bg-[#09090b] text-zinc-100 antialiased">
      <OpsSidebar
        view={view}
        sidebarOpen={sidebarOpen}
        navItems={navItems}
        operations={operations}
        activeIncidentCount={activeIncidentCount}
        globalHealthOk={globalHealthOk}
        backupAgeMin={backupAgeMin}
        onSelectView={setView}
        onClose={() => setSidebarOpen(false)}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <OpsTopbar
          view={view}
          days={days}
          liveMode={liveMode}
          environmentLabel={environmentLabel}
          autoRefresh={autoRefresh}
          onToggleSidebar={() => setSidebarOpen(v => !v)}
          onChangeDays={d => void refresh(d)}
          onToggleAutoRefresh={() => setAutoRefresh(v => !v)}
          onRefresh={() => void refresh(days)}
          onExportCsv={exportCsv}
        />

        <main className="mx-auto grid w-full max-w-360 gap-4 p-5">
          {staleError ? (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-500/35 bg-amber-500/12 px-3.5 py-2.5 text-xs text-amber-200">
              <span>Stale snapshot shown — {staleError}</span>
              <button
                type="button"
                onClick={() => void refresh(days)}
                className="rounded-md border border-amber-500/40 bg-amber-500/20 px-2.5 py-1 text-[11px] font-medium text-amber-100"
              >
                Retry
              </button>
            </div>
          ) : (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-zinc-800 bg-[#111113] px-3.5 py-2.5 text-xs text-zinc-400">
              <span>
                Updated {timeFmt.format(new Date(snapshot.as_of))} UTC · {numFmt.format(snapshot.test_workspaces_excluded)} test workspaces excluded · All mutations log to Audit Log.
              </span>
              <code className="rounded border border-zinc-800 bg-[#09090b] px-2 py-0.5 font-mono text-[11px] text-zinc-400">
                {view === 'overview' ? `${VIEW_META[view].endpoint}?days=${days}` : VIEW_META[view].endpoint}
              </code>
            </div>
          )}

          {/* OVERVIEW */}
          {view === 'overview' && (
            <OpsOverviewSection
              snapshot={snapshot}
              days={days}
              attentionItems={attentionItems}
              openFailedCount={openFailedCount}
              openSupportCount={openSupportCount}
              handoffCount={handoffCount}
              flaggedRefundCount={flaggedRefundCount}
              maxAccepted={maxAccepted}
              onNavigate={setView}
            />
          )}

          {view === 'delivery' && (
            <OpsDeliverySection
              delivery={snapshot.delivery}
              openFailedCount={openFailedCount}
              failedDeliveries={failedDeliveries}
              pollingStreams={PREVIEW_POLLING}
              copiedId={copiedId}
              onCopyEventId={handleCopyEventId}
            />
          )}

          {view === 'workspaces' && (
            <OpsWorkspacesSection
              workspaces={filteredWorkspaces}
              wsSearch={wsSearch}
              wsPlan={wsPlan}
              wsStatus={wsStatus}
              onSearchChange={setWsSearch}
              onPlanChange={setWsPlan}
              onStatusChange={setWsStatus}
              onSelectWorkspace={setSelectedWsSlug}
            />
          )}

          {view === 'billing' && (
            <OpsBillingSection
              billing={snapshot.billing}
              days={days}
              flaggedRefundCount={flaggedRefundCount}
              refunds={refunds}
              refundNote={refundNote}
              confirmRefundRef={confirmRefundRef}
              expiringPasses={PREVIEW_EXPIRING}
              onRefundNoteChange={setRefundNote}
              onConfirmRefundRefChange={setConfirmRefundRef}
              onRefundDecision={handleRefundDecision}
            />
          )}

          {/* SUPPORT INBOX */}
          {view === 'support' && (
            <OpsSupportInbox
              threads={threads}
              onSelectThread={id => setThreads(prev => prev.map(t => (t.id === id ? { ...t, unread: false } : t)))}
              onClaim={handleClaimThread}
              onSendMessage={handleSendMessage}
              onChangePriority={handleChangePriority}
              onToggleResolve={handleToggleResolve}
              onJumpWorkspace={slug => {
                setWsSearch(slug);
                setSelectedWsSlug(slug);
                setView('workspaces');
              }}
              onJumpDelivery={() => setView('delivery')}
            />
          )}


          {view === 'incidents' && (
            <OpsIncidentsSection
              incidents={incidents}
              maintenances={maintenances}
              incTitle={incTitle}
              incComponent={incComponent}
              incSeverity={incSeverity}
              incMessage={incMessage}
              incUpdateDrafts={incUpdateDrafts}
              mntTitle={mntTitle}
              mntComponent={mntComponent}
              mntStart={mntStart}
              mntEnd={mntEnd}
              mntError={mntError}
              mntMessage={mntMessage}
              onIncTitleChange={setIncTitle}
              onIncComponentChange={setIncComponent}
              onIncSeverityChange={setIncSeverity}
              onIncMessageChange={setIncMessage}
              onIncUpdateDraftsChange={setIncUpdateDrafts}
              onCreateIncident={handleCreateIncident}
              onAddIncidentUpdate={handleAddIncidentUpdate}
              onResolveIncident={handleResolveIncident}
              onMntTitleChange={setMntTitle}
              onMntComponentChange={setMntComponent}
              onMntStartChange={setMntStart}
              onMntEndChange={setMntEnd}
              onMntErrorChange={setMntError}
              onMntMessageChange={setMntMessage}
              onCreateMaintenance={handleCreateMaintenance}
              onCompleteMaintenance={handleCompleteMaintenance}
            />
          )}

          {view === 'audit' && (
            <OpsAuditSection
              entries={filteredAudit}
              auditSearch={auditSearch}
              auditCat={auditCat}
              onSearchChange={setAuditSearch}
              onCategoryChange={setAuditCat}
            />
          )}

          {view === 'system' && (
            <OpsSystemSection
              operations={operations}
              backupAgeMin={backupAgeMin}
              backupApproaching={backupApproaching}
            />
          )}
        </main>
      </div>

      {/* Workspace Detail Drawer */}
      {selectedWorkspace && (
        <WorkspaceDetailDrawer
          workspace={selectedWorkspace}
          onClose={() => setSelectedWsSlug(null)}
          onToggleSuspend={handleToggleWsSuspend}
          onGrantCredits={handleGrantCredits}
          onOverrideQuota={handleOverrideQuota}
          onToggleDestinationPause={handleToggleDestPause}
        />
      )}
    </div>
  );
}

