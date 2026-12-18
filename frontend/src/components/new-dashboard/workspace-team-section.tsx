/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { useState } from 'react';
import { StatusPill } from './ui-primitives';
import { useLiveWorkspaceTeam } from './use-live-workspace-team';

export function WorkspaceTeamSection({
  workspaceNameInput, setWorkspaceNameInput, triggerToast, onSaveWorkspace,
  canRenameWorkspace, workspaceSaving, activeWorkspaceTeamId,
  live, workspace, inviteEmail, setInviteEmail, userAccount, teamMembers,
  setTeamMembers, inviteRole, setInviteRole, setMemberToRemove,
}) {
  const roster = useLiveWorkspaceTeam(live ? activeWorkspaceTeamId : null);
  const rows = live ? [...(roster.team?.members ?? []).map((row) => ({ ...row, status: 'Active' })),
    ...(roster.team?.invitations ?? []).map((row) => ({ ...row, status: 'Pending Invite' }))].map((row) => ({
    ...row,
    role: row.role[0].toUpperCase() + row.role.slice(1),
    name: row.email,
    projectAccess: '—',
  })) : teamMembers;
  const [removal, setRemoval] = useState(null);
  const currentRemoval = live && removal?.workspaceId === activeWorkspaceTeamId ? removal : null;
  const canRemove = (row) => row.status === 'Pending Invite'
    ? roster.canCancelInvitation(row.id)
    : roster.canManageMember(row.id);
  const beginRemoval = (row) => {
    if (!live) {
      setMemberToRemove(row);
    } else if (canRemove(row) && !roster.saving) {
      setRemoval({ workspaceId: activeWorkspaceTeamId, row });
    }
  };
  async function confirmRemoval() {
    if (!currentRemoval || !canRemove(currentRemoval.row) || roster.saving) return;
    const { row } = currentRemoval;
    const invitation = row.status === 'Pending Invite';
    try {
      const confirmed = invitation
        ? await roster.cancelInvitation(row.id)
        : await roster.removeMember(row.id);
      if (confirmed) triggerToast(invitation ? 'Invitation canceled' : 'Member removed', 'The workspace change was confirmed.');
    } catch (error) {
      triggerToast(invitation ? 'Cancellation not confirmed' : 'Removal not confirmed', error.message);
    } finally {
      setRemoval(null);
    }
  }
  const liveInviteRole = live && roster.team?.role !== 'owner' && inviteRole === 'Admin' ? 'Viewer' : inviteRole;
  return (
    <div className="space-y-6">
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4">
                  <h2 className="text-sm font-semibold text-zinc-100">Organization Profile</h2>
                  <div className="space-y-3 text-xs">
                    <div>
                      <label className="text-zinc-400 block mb-1">Workspace Name</label>
                      <div className="flex gap-2">
                        <input
                          type="text"
                          aria-label="Workspace Name"
                          value={workspaceNameInput}
                          disabled={!canRenameWorkspace || workspaceSaving}
                          maxLength={120}
                          onChange={(e) => setWorkspaceNameInput(e.target.value)}
                          className="flex-1 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                        />
                        <button
                          type="button"
                          disabled={!canRenameWorkspace || workspaceSaving}
                          onClick={onSaveWorkspace}
                          className="px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium cursor-pointer"
                        >
                          {workspaceSaving ? "Saving…" : "Save"}
                        </button>
                      </div>
                    </div>

                    <div className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 space-y-2">
                      <div className="flex items-center justify-between">
                        <span className="text-zinc-400">Webhook Delivery</span>
                        <span className="font-mono text-emerald-400">
                          {live?'—':workspace.dataPlaneStatus}
                        </span>
                      </div>
                      <div className="flex items-center justify-between">
                        <span className="text-zinc-400">Tenant Isolation</span>
                        <span className="font-mono text-zinc-200">{live?'—':workspace.tenantIsolation}</span>
                      </div>
                      <div className="flex items-center justify-between">
                        <span className="text-zinc-400">Default Protection</span>
                        <span className="font-mono text-indigo-300">{live?'—':'Durable Outbox + Optional Auto-Replay'}</span>
                      </div>
                    </div>
                  </div>
                </div>

                <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4">
                  <h2 className="text-sm font-semibold text-zinc-100">Invite Team Collaborator</h2>
                  <form
                    onSubmit={async (e) => {
                      e.preventDefault();
                      const email = inviteEmail.trim();
                      if (!email) return;
                      if (live) {
                        try {
                          if (!await roster.sendInvitation(email, liveInviteRole)) return;
                          setInviteEmail('');
                          triggerToast('Invitation sent', 'The workspace invitation was sent.');
                        } catch (error) {
                          triggerToast('Invitation not confirmed', error.message);
                        }
                        return;
                      }
                      if (userAccount.email.toLowerCase() === inviteEmail.trim().toLowerCase() || teamMembers.some(m => m.email.toLowerCase() === inviteEmail.trim().toLowerCase())) { triggerToast('Already invited', 'This email already belongs to the workspace.'); return; }
                      setTeamMembers((prev) => [
                        ...prev,
                        {
                          id: `mem_${crypto.randomUUID()}`,
                          name: inviteEmail.trim().split('@')[0],
                          email: inviteEmail.trim().toLowerCase(),
                          role: inviteRole,
                          mfaEnabled: false,
                          projectAccess: 'All Projects',
                          status: 'Pending Invite',
                        },
                      ]);
                      setInviteEmail('');
                      triggerToast('Invitation created', `Saved a local invitation for ${inviteEmail}; no email was sent.`);
                    }}
                    className="text-xs"
                  >
                    <fieldset disabled={live && (!roster.team?.canInvite || roster.saving)} className="grid min-w-0 gap-3">
                      <input
                        type="email"
                        maxLength={150}
                        value={inviteEmail}
                        onChange={(e) => setInviteEmail(e.target.value)}
                        placeholder="colleague@company.com"
                        className="min-h-11 w-full min-w-0 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                      />
                      <div className="flex flex-wrap items-center gap-3">
                        <select
                          value={liveInviteRole}
                          onChange={(e) => setInviteRole(e.target.value)}
                          className="min-h-11 max-w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-200"
                        >
                          <option value="Admin" disabled={live && roster.team?.role !== 'owner'}>Role: Admin</option>
                          <option value="Developer">Role: Developer</option>
                          <option value="Viewer">Role: Viewer</option>
                        </select>
                        <button
                          type="submit"
                          className="min-h-11 min-w-[10rem] flex-1 px-3 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium cursor-pointer"
                        >
                          Send Workspace Invite
                        </button>
                      </div>
                    </fieldset>
                  </form>
                </div>
              </div>

              <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500 bg-[#0c0c0e]">
                      <th className="py-2.5 px-4">Member</th>
                      <th className="py-2.5 px-4">Role</th>
                      <th className="py-2.5 px-4">Project Access</th>
                      <th className="py-2.5 px-4">MFA</th>
                      <th className="py-2.5 px-4 text-right">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-800/70 text-xs">
                    {rows.length===0 && <tr><td colSpan={5} className="py-10 text-center text-zinc-500">{live && !roster.team ? (roster.loading ? 'Loading workspace team…' : 'Workspace team unavailable.') : 'No team members or invitations yet.'}</td></tr>}
                    {rows.map((m) => (
                      <tr key={m.status + m.id}>
                        <td className="py-3 px-4">
                          {!live && <div className="font-medium text-zinc-100">{m.name}</div>}
                          <div className="text-zinc-500 font-mono text-[11px]">{m.email}</div>
                        </td>
                        <td className="py-3 px-4 font-mono text-indigo-300">
                          {m.role === 'Owner' ? m.role : (
                            <select
                              aria-label={'Role for ' + m.email}
                              value={m.role}
                              disabled={live && (m.status !== 'Active' || !roster.canManageMember(m.id) || roster.saving)}
                              className="rounded-lg border border-zinc-800 bg-[#09090b] p-1.5 text-xs"
                              onChange={async (event) => {
                                const role = event.target.value;
                                if (!live) {
                                  setTeamMembers(prev => prev.map(member => member.id === m.id && member.role !== 'Owner' ? { ...member, role } : member));
                                  return;
                                }
                                if (m.status !== 'Active') return;
                                try {
                                  if (await roster.changeMemberRole(m.id, role))
                                    triggerToast('Role updated', 'The member’s workspace role was updated.');
                                } catch (error) {
                                  triggerToast('Role change not confirmed', error.message);
                                }
                              }}
                            >
                              <option disabled={live && roster.team?.role !== 'owner'}>Admin</option>
                              <option>Developer</option>
                              {m.role === 'Contributor' && <option disabled={live}>Contributor</option>}
                              <option>Viewer</option>
                            </select>
                          )}
                        </td>
                        <td className="py-3 px-4 text-zinc-400">{m.projectAccess}</td>
                        <td className="py-3 px-4 font-mono">
                          {live ? '—' : m.mfaEnabled ? (
                            <span className="text-emerald-400">TOTP Enabled</span>
                          ) : (
                            <span className="text-zinc-500">Not Enrolled</span>
                          )}
                        </td>
                        <td className="py-3 px-4 text-right">
                          <div className="flex flex-wrap justify-end items-center gap-2"><StatusPill status={m.status} />{m.role !== 'Owner' && <button type="button" aria-label={'Remove member '+m.email} className="px-2 py-1 rounded-lg border border-zinc-800 text-rose-300" disabled={live && (!canRemove(m) || roster.saving)} onClick={()=>beginRemoval(m)}>{m.status==='Pending Invite'?'Cancel invite':'Remove'}</button>}</div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {currentRemoval && (canRemove(currentRemoval.row) || roster.saving) && (
                <TeamRemovalDialog
                  member={currentRemoval.row}
                  live
                  saving={roster.saving}
                  onCancel={() => setRemoval(null)}
                  onConfirm={confirmRemoval}
                />
              )}
            </div>
  );
}

export function TeamRemovalDialog({ member, live = false, saving = false, onCancel, onConfirm }) {
  const invitation = member.status === 'Pending Invite';
  return (
    <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
      <div role="dialog" aria-modal="true" aria-label="Remove team member"
        className="w-full max-w-md rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4">
        <h3 className="text-sm font-semibold text-zinc-100">{invitation ? 'Cancel invitation?' : 'Remove team member?'}</h3>
        <p className="text-xs text-zinc-400 break-all">
          {live ? invitation
            ? `The pending invitation for ${member.email} will be canceled.`
            : `${member.email} will lose access to this workspace.`
            : `${member.email} will be removed from this environment's local team.`}
        </p>
        <div className="flex justify-end gap-2">
          <button type="button" disabled={saving} onClick={onCancel}
            className="px-3 py-2 rounded-lg border border-zinc-700 text-xs">Cancel</button>
          <button type="button" disabled={saving} onClick={onConfirm}
            className="px-3 py-2 rounded-lg bg-rose-600 text-white text-xs">
            {saving ? 'Working…' : 'Confirm Removal'}
          </button>
        </div>
      </div>
    </div>
  );
}
