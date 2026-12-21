/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { PlanUpgradeNotice } from "./plan-upgrade";
import { sourceProviderDisplayName } from './native-source-catalog';
import { ShieldAlert, X } from 'lucide-react';
import { CompactSelect } from './compact-select';
import { EventInspectorDrawer } from './event-inspector-drawer';
import { ResourceEditDialog } from './resource-edit-dialog';

export function DashboardOverlays({
  previewProviders,
  activeEnvironment, canCreateLive, canDestination,
  selectedEvent, copiedId, copyToClipboard, handleReplayEvent, canLiveReplay, setSelectedEventId, live,
  memberToRemove, setMemberToRemove, setTeamMembers, resourceEdit, scope, liveSourceBusy,
  setResourceEdit, saveResourceEdit, resourceDelete, setResourceDelete, confirmResourceDeletion,
  showAddSourceModal, handleCreateSource, setShowAddSourceModal, newSourceProvider,
  setNewSourceProvider, newSourceName, setNewSourceName, showAddDestModal,
  handleCreateDestination, setShowAddDestModal, newDestName, setNewDestName,
  newDestUrl, setNewDestUrl, replayAccess, newDestAutoReplayEnabled,
  setNewDestAutoReplayEnabled, newDestAutoReplayMode, setNewDestAutoReplayMode,
  newDestAutoReplayMaxAttempts, setNewDestAutoReplayMaxAttempts, showCreateProjectModal,
  handleCreateProject, projectSaving, setShowCreateProjectModal, newProjectName,
  setNewProjectName, showDeleteAccountModal, handleConfirmDeleteAccount, accountBusy, authenticated,
  setShowDeleteAccountModal, deleteAccountConfirmText, setDeleteAccountConfirmText,
  userAccount, projectToDelete, setProjectToDelete, handleConfirmDeleteProject, deleteConfirmSlug, destinationCapacityFeature,
  setDeleteConfirmSlug,
}) {
  return (
    <>
      {/* MODULAR SLIDE-OVER EVENT INSPECTOR DRAWER */}
      <EventInspectorDrawer
        selectedEvent={selectedEvent}
        copiedId={copiedId}
        onCopy={copyToClipboard}
        onReplay={handleReplayEvent}
        canLiveReplay={canLiveReplay}
        onClose={() => setSelectedEventId(null)}
        live={live}
      />

      {/* ===================================================================== */}
      {/* MODAL: REGISTER INBOUND SOURCE                                        */}
      {/* ===================================================================== */}
      {memberToRemove && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Remove team member"
            className="w-full max-w-md rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"
          >
            <h3 className="text-sm font-semibold text-zinc-100">
              {memberToRemove.status === "Pending Invite"
                ? "Cancel invitation?"
                : "Remove team member?"}
            </h3>
            <p className="text-xs text-zinc-400 break-all">
              {memberToRemove.email} will be removed from this environment's
              local team.
            </p>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                className="px-3 py-2 rounded-lg border border-zinc-700 text-xs"
                onClick={() => setMemberToRemove(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="px-3 py-2 rounded-lg bg-rose-600 text-white text-xs"
                onClick={() => {
                  setTeamMembers((prev) =>
                    prev.filter(
                      (m) => m.id !== memberToRemove.id || m.role === "Owner",
                    ),
                  );
                  setMemberToRemove(null);
                }}
              >
                Confirm Removal
              </button>
            </div>
          </div>
        </div>
      )}
      {resourceEdit && (
        <ResourceEditDialog
          key={scope + ":" + resourceEdit.item.id}
          kind={resourceEdit.kind}
          item={resourceEdit.item}
          deduplicationReadOnly={live && resourceEdit.kind === "source"}
          saving={live && resourceEdit.kind === "source" && liveSourceBusy}
          onCancel={() => setResourceEdit(null)}
          onSave={(values) =>
            saveResourceEdit(resourceEdit.kind, resourceEdit.item.id, values)
          }
        />
      )}
      {resourceDelete && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <div
            role="dialog"
            aria-modal="true"
            aria-label={"Delete " + resourceDelete.kind}
            className="w-full max-w-md rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"
          >
            <h3 className="text-sm font-semibold text-zinc-100">
              Delete {resourceDelete.kind}?
            </h3>
            <p className="text-xs text-zinc-400 break-words">
              {resourceDelete.item.name} and its connected routes will be
              removed from this project. Historical event records will remain.
            </p>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                className="px-3 py-2 rounded-lg border border-zinc-700 text-xs"
                onClick={() => setResourceDelete(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="px-3 py-2 rounded-lg bg-rose-600 text-white text-xs"
                onClick={confirmResourceDeletion}
              >
                Confirm Deletion
              </button>
            </div>
          </div>
        </div>
      )}
      {showAddSourceModal && activeEnvironment === 'Testing' && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <form
            onSubmit={handleCreateSource}
            role="dialog"
            aria-modal="true"
            aria-label="Create Inbound Webhook Source"
            className="w-full max-w-md max-h-[90dvh] overflow-y-auto rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-zinc-100">
                Create Inbound Webhook Source
              </h3>
              <button
                type="button"
                onClick={() => setShowAddSourceModal(false)}
                className="text-zinc-500 hover:text-zinc-300 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="space-y-3 text-xs">
              <div>
                <label className="text-zinc-400 block mb-1">
                  Provider
                </label>
                <CompactSelect
                  label="Provider"
                  value={newSourceProvider}
                  onChange={setNewSourceProvider}
                  groups={previewProviders.groups.map(({ label, providers }) => ({
                    label,
                    options: providers.map(provider => ({ value: provider, label: sourceProviderDisplayName(provider) })),
                  }))}
                />
                <p className="mt-1.5 text-zinc-400">Simulated in Testing. See the Source Catalog for verification details.</p>
              </div>
              <div>
                <label className="text-zinc-400 block mb-1">
                  Source Display Name
                </label>
                <input
                  type="text"
                  required
                  aria-label="Source Display Name"
                  value={newSourceName}
                  onChange={(e) => setNewSourceName(e.target.value)}
                  placeholder="e.g. Stripe EU Subscriptions"
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                />
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowAddSourceModal(false)}
                className="px-3 py-1.5 rounded-lg bg-zinc-900 text-xs text-zinc-400 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="px-4 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
              >
                Provision Source URL
              </button>
            </div>
          </form>
        </div>
      )}

      {/* ===================================================================== */}
      {/* MODAL: REGISTER DESTINATION (WITH OPTIONAL AUTO-REPLAY CONFIG)        */}
      {/* ===================================================================== */}
      {showAddDestModal && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <form
            onSubmit={handleCreateDestination}
            role="dialog"
            aria-modal="true"
            aria-label="Register Outbound Destination"
            className="w-full max-w-md max-h-[90dvh] overflow-y-auto rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-zinc-100">
                Register Outbound Destination
              </h3>
              <button
                type="button"
                onClick={() => setShowAddDestModal(false)}
                className="text-zinc-500 hover:text-zinc-300 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="space-y-3 text-xs">
              <div>
                <label className="text-zinc-400 block mb-1">
                  Destination Name
                </label>
                <input
                  type="text"
                  required
                  aria-label="Destination Name"
                  value={newDestName}
                  onChange={(e) => setNewDestName(e.target.value)}
                  placeholder="e.g. Analytics Warehouse Hook"
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                />
              </div>
              <div>
                <label className="text-zinc-400 block mb-1">
                  HTTPS Receiver URL
                </label>
                <input
                  type="url"
                  required
                  aria-label="HTTPS Receiver URL"
                  value={newDestUrl}
                  onChange={(e) => setNewDestUrl(e.target.value)}
                  placeholder="https://api.yourdomain.com/webhooks/hookstride"
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-100"
                />
              </div>

              {live && canDestination("standardWebhooks") && (
                <label className="block text-zinc-400 space-y-1">
                  Signing Protocol
                  <select
                    name="signing_protocol"
                    defaultValue="hookstride_hmac"
                    className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                  >
                    <option value="hookstride_hmac">Hookstride HMAC (default)</option>
                    <option value="standard_webhooks">Standard Webhooks (whsec_)</option>
                  </select>
                  <span className="block text-[11px] text-zinc-500">To change the signing protocol later, register a new destination.</span>
                </label>
              )}

              {/* Optional Auto-Replay Policy Opt-In */}
              <div className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 space-y-2.5">
                <div className="flex items-center justify-between">
                  <div>
                    <span className="font-medium text-zinc-100 block">
                      Automatic Outage Replay (Optional)
                    </span>
                    <span className="text-[11px] text-zinc-500">
                      {live ? "Uses the server's plan default; adjust after registration." : "Drain DLQ automatically when receiver recovers"}
                    </span>
                  </div>
                  <button
                    type="button"
                    disabled={live || !replayAccess.automatic}
                    onClick={() => setNewDestAutoReplayEnabled((v) => !v)}
                    className={`px-2.5 py-1 rounded font-mono text-[11px] border cursor-pointer ${
                      newDestAutoReplayEnabled
                        ? "bg-indigo-600/20 text-indigo-200 border-indigo-500/40"
                        : "bg-zinc-900 text-zinc-400 border-zinc-700"
                    }`}
                  >
                    {live ? "Plan default" : !replayAccess.automatic
                      ? "Flex / Team"
                      : newDestAutoReplayEnabled
                        ? "Enabled"
                        : "Off"}
                  </button>
                </div>

                <PlanUpgradeNotice feature="automatic_replay" onBeforeBilling={() => setShowAddDestModal(false)} />
                {destinationCapacityFeature && <PlanUpgradeNotice feature={destinationCapacityFeature} onBeforeBilling={()=>setShowAddDestModal(false)}/>}

                {!live &&
                  replayAccess.automatic &&
                  newDestAutoReplayEnabled && (
                    <div className="grid grid-cols-2 gap-2 pt-1 font-mono text-[11px]">
                      <select
                        value={newDestAutoReplayMode}
                        onChange={(e) =>
                          setNewDestAutoReplayMode(e.target.value)
                        }
                        className="bg-[#111113] border border-zinc-800 rounded px-2 py-1.5 text-zinc-200"
                      >
                        <option value="on-recovery">
                          On Endpoint Recovery
                        </option>
                        <option value="scheduled">Scheduled Sweeps</option>
                      </select>
                      <select
                        value={newDestAutoReplayMaxAttempts}
                        onChange={(e) =>
                          setNewDestAutoReplayMaxAttempts(
                            Number(e.target.value),
                          )
                        }
                        className="bg-[#111113] border border-zinc-800 rounded px-2 py-1.5 text-zinc-300"
                      >
                        <option value={3}>Max 3 Replays</option>
                        <option value={5}>Max 5 Replays</option>
                        <option value={10}>Max 10 Replays</option>
                      </select>
                    </div>
                  )}
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowAddDestModal(false)}
                className="px-3 py-1.5 rounded-lg bg-zinc-900 text-xs text-zinc-400 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={!canDestination("create") || !!destinationCapacityFeature}
                className="px-4 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
              >
                Create Destination
              </button>
            </div>
          </form>
        </div>
      )}

      {/* ===================================================================== */}
      {/* MODAL: CREATE PROJECT                                                 */}
      {/* ===================================================================== */}
      {showCreateProjectModal && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <form
            onSubmit={handleCreateProject}
            className="w-full max-w-md max-h-[90dvh] overflow-y-auto rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-zinc-100">
                Create Application Project
              </h3>
              <button
                type="button"
                onClick={() => setShowCreateProjectModal(false)}
                className="text-zinc-500 hover:text-zinc-300 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="space-y-3 text-xs">
              <div>
                <label className="text-zinc-400 block mb-1">
                  Project Display Name
                </label>
                <input
                  type="text"
                  required
                  value={newProjectName}
                  onChange={(e) => setNewProjectName(e.target.value)}
                  placeholder="e.g. Checkout Core EU"
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                />
              </div>
              <div>
                <label className="text-zinc-400 block mb-1">Environment</label>
                <div className="rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-zinc-100">
                  {activeEnvironment}
                </div>
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowCreateProjectModal(false)}
                className="px-3 py-1.5 rounded-lg bg-zinc-900 text-xs text-zinc-400 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={projectSaving || (live && !canCreateLive)}
                className="px-4 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
              >
                {projectSaving ? "Provisioning…" : "Provision Project"}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* ===================================================================== */}
      {/* MODAL: DELETE PROJECT CONFIRMATION                                    */}
      {/* ===================================================================== */}
      {projectToDelete && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <form
            onSubmit={handleConfirmDeleteProject}
            className="w-full max-w-md rounded-xl bg-[#111113] border border-rose-500/35 p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-rose-400">
                <ShieldAlert className="w-4 h-4" />
                <h3 className="text-sm font-semibold text-zinc-100">
                  Delete Project Permanently
                </h3>
              </div>
              <button
                type="button"
                onClick={() => {
                  setProjectToDelete(null);
                  setDeleteConfirmSlug("");
                }}
                className="text-zinc-500 hover:text-zinc-300 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="space-y-2.5 text-xs">
              <p className="text-zinc-300 leading-relaxed">
                This will permanently remove{" "}
                <strong className="text-zinc-100">
                  {projectToDelete.name}
                </strong>
                , deprovision its ingestion URLs, and revoke project-scoped API
                keys.
              </p>
              <div>
                <label className="text-zinc-400 block mb-1">
                  Type{" "}
                  <span className="font-mono text-rose-300">
                    {live ? projectToDelete.name : projectToDelete.slug}
                  </span>{" "}
                  to confirm:
                </label>
                <input
                  type="text"
                  required
                  value={deleteConfirmSlug}
                  onChange={(e) => setDeleteConfirmSlug(e.target.value)}
                  placeholder={
                    live ? projectToDelete.name : projectToDelete.slug
                  }
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-100 focus:outline-none focus:border-rose-500/60"
                />
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => {
                  setProjectToDelete(null);
                  setDeleteConfirmSlug("");
                }}
                className="px-3 py-1.5 rounded-lg bg-zinc-900 text-xs text-zinc-400 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={
                  projectSaving ||
                  (live
                    ? deleteConfirmSlug !== projectToDelete.name
                    : deleteConfirmSlug.trim() !== projectToDelete.slug)
                }
                className="px-4 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 disabled:opacity-40 text-xs font-medium text-white cursor-pointer"
              >
                Delete Project
              </button>
            </div>
          </form>
        </div>
      )}

      {/* ===================================================================== */}
      {/* MODAL: DELETE PERSONAL ACCOUNT CONFIRMATION                           */}
      {/* ===================================================================== */}
      {showDeleteAccountModal && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <form
            onSubmit={handleConfirmDeleteAccount}
            className="w-full max-w-md rounded-xl bg-[#111113] border border-rose-500/35 p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-rose-400">
                <ShieldAlert className="w-4 h-4" />
                <h3 className="text-sm font-semibold text-zinc-100">
                  Delete Account Permanently
                </h3>
              </div>
              <button
                type="button"
                disabled={accountBusy === "delete"}
                onClick={() => {
                  setShowDeleteAccountModal(false);
                  setDeleteAccountConfirmText("");
                }}
                className="text-zinc-500 hover:text-zinc-300 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="space-y-2.5 text-xs">
              <p className="text-zinc-300 leading-relaxed">
                You are about to permanently delete{" "}
                <strong className="text-zinc-100">
                  {userAccount.fullName}
                </strong>{" "}
                (
                <span className="font-mono text-zinc-200">
                  {userAccount.email}
                </span>
                ). All active sessions and personal access tokens will be
                revoked immediately.
              </p>
              <div>
                <label className="text-zinc-400 block mb-1">
                  Type{" "}
                  <span className="font-mono text-rose-300">
                    {userAccount.email}
                  </span>{" "}
                  to confirm:
                </label>
                <input
                  type="text"
                  required
                  disabled={accountBusy === "delete"}
                  value={deleteAccountConfirmText}
                  onChange={(e) => setDeleteAccountConfirmText(e.target.value)}
                  placeholder={userAccount.email}
                  className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-100 focus:outline-none focus:border-rose-500/60"
                />
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => {
                  setShowDeleteAccountModal(false);
                  setDeleteAccountConfirmText("");
                }}
                className="px-3 py-1.5 rounded-lg bg-zinc-900 text-xs text-zinc-400 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={accountBusy === "delete" || (authenticated ? !userAccount.email || deleteAccountConfirmText !== userAccount.email : deleteAccountConfirmText.trim() !== userAccount.email)}
                className="px-4 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 disabled:opacity-40 text-xs font-medium text-white cursor-pointer"
              >
                Permanently Delete Account
              </button>
            </div>
          </form>
        </div>
      )}
    </>
  );
}
