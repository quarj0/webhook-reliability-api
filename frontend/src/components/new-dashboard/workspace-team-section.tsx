/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { useRef, useState } from 'react';
import { liveRequest } from './live-dashboard-api';
import { StatusPill } from './ui-primitives';
import { PlanUpgradeNotice, usePlanRestriction } from './plan-upgrade';
import { useLiveWorkspaceTeam } from './use-live-workspace-team';
import { WorkspaceSAMLSettings } from './workspace-saml-settings';
import { useProjectDeliveryPosture } from './use-project-delivery-posture';

export function WorkspaceTeamSection({
  workspaceNameInput, setWorkspaceNameInput, triggerToast, onSaveWorkspace,
  canRenameWorkspace, workspaceSaving, activeWorkspaceTeamId, inventory, onWorkspaceChanged,
  deliveryProjectId, deliveryInTesting,
  live, workspace, inviteEmail, setInviteEmail, userAccount, teamMembers,
  setTeamMembers, inviteRole, setInviteRole, setMemberToRemove,
}) {
  const roster = useLiveWorkspaceTeam(live ? activeWorkspaceTeamId : null);
  const deliveryProject = live && deliveryProjectId
    ? inventory.projects.find(project => project.id === deliveryProjectId && project.accountId === activeWorkspaceTeamId)
    : null;
  const delivery = useProjectDeliveryPosture(deliveryProject?.id ?? null);
  const count = roster.team?.productionProjectCount;
  const access = typeof count === 'number' ? count + (count === 1 ? ' Production project' : ' Production projects')
    : 'Not reported';
  const inviteLocked = usePlanRestriction("team_invitations", live && roster.team ? roster.team.canInvite : undefined);
  const rows = live ? [...(roster.team?.members ?? []).map((row) => ({ ...row, status: 'Active' })),
    ...(roster.team?.invitations ?? []).map((row) => ({ ...row, status: 'Pending Invite' }))].map((row) => ({
    ...row,
    role: row.role[0].toUpperCase() + row.role.slice(1),
    name: row.email,
    projectAccess: row.status === 'Pending Invite' ? 'After acceptance' : access,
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
  const [transfer, setTransfer] = useState(null);
  const [confirmEmail, setConfirmEmail] = useState('');
  const [factor, setFactor] = useState('');
  const [transferError, setTransferError] = useState('');
  async function confirmTransfer(event) {
    event.preventDefault();
    if (!transfer || roster.saving) return;
    try {
      if (await roster.transferOwner(transfer.id, confirmEmail, factor)) {
        // The server revokes both owners' tokens after the transfer.
        window.location.replace('/login');
      }
    } catch (error) { setTransferError(error.message); }
    finally {setFactor('');}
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
                          {!live ? workspace.dataPlaneStatus : !deliveryProject ? deliveryInTesting ? 'Open Production to verify delivery' : 'Select a Production project' : delivery.loading ? 'Checking selected project…' : delivery.data?.observed_at ? 'Worker recently observed' : delivery.data ? 'No recent observation' : 'Not reported'}
                        </span>
                      </div>
                      <div className="flex items-center justify-between">
                        <span className="text-zinc-400">Tenant Isolation</span>
                        <span className="font-mono text-zinc-200">{!live ? workspace.tenantIsolation : roster.team ? 'Workspace membership' : 'Not reported'}</span>
                      </div>
                      <div className="flex items-center justify-between">
                        <span className="text-zinc-400">Default Protection</span>
                        <span className="font-mono text-indigo-300">{!live ? 'Durable Outbox + Optional Auto-Replay' : delivery.data ? 'Public receivers · diagnostic redaction' : 'Not reported'}</span>
                      </div>
                    </div>
                    {deliveryProject && <p className="text-zinc-500">Delivery and protection describe the selected project ({deliveryProject.name}), not the whole workspace.</p>}
                  </div>
                </div>

                <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4">
                  <h2 className="text-sm font-semibold text-zinc-100">Invite Team Collaborator</h2>
                  <form
                    onSubmit={async (e) => {
                      e.preventDefault();
                      const email = inviteEmail.trim();
                      if (!email || inviteLocked) return;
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
                    <fieldset disabled={inviteLocked || (live && (!roster.team?.canInvite || roster.saving))} className="grid min-w-0 gap-3">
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
                  <PlanUpgradeNotice feature="team_invitations" included={live && roster.team ? roster.team.canInvite : undefined} />
                  {live && !inviteLocked && !roster.team?.canInvite && <p className="text-xs text-zinc-400">{roster.loading ? "Checking invitation access…" : roster.team ? "Workspace invitations require an active Flex or Team plan." : "Workspace invitation access is not available."}</p>}
                </div>
              </div>

              {live && <WorkspaceLifecycle inventory={inventory} workspaceId={activeWorkspaceTeamId} busy={workspaceSaving || roster.saving} onChange={onWorkspaceChanged} />}
              {live && roster.team?.role === 'owner' && <WorkspaceSAMLSettings key={roster.team.id} team={roster.team} />}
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
                          {live ? (m.id === roster.team?.selfMembershipId && typeof roster.team?.selfAuthenticatorEnabled === 'boolean'
                            ? roster.team.selfAuthenticatorEnabled ? 'TOTP enabled (you)' : 'Not enrolled (you)'
                            : m.status === 'Pending Invite' ? 'After acceptance' : 'Private') : m.mfaEnabled ? (
                            <span className="text-emerald-400">TOTP Enabled</span>
                          ) : (
                            <span className="text-zinc-500">Not Enrolled</span>
                          )}
                        </td>
                        <td className="py-3 px-4 text-right">
                          <div className="flex flex-wrap justify-end items-center gap-2"><StatusPill status={m.status} />
                            {live && m.status === 'Pending Invite' && <button type="button" disabled={!roster.team?.canInvite || !roster.canCancelInvitation(m.id) || roster.saving} className="px-2 py-1 rounded-lg border border-zinc-800" onClick={async()=>{try {if(await roster.resendInvitation(m.id)) triggerToast('Invitation resent','The replacement invitation was confirmed.');} catch(error){triggerToast('Resend not confirmed',error.message);}}}>Resend</button>}
                            {live && m.status === 'Active' && m.role !== 'Owner' && roster.team?.role === 'owner' && <button type="button" disabled={roster.saving} className="px-2 py-1 rounded-lg border border-zinc-800" onClick={()=>{setTransfer(m);setConfirmEmail('');setFactor('');setTransferError('');}}>Transfer ownership</button>}{m.role !== 'Owner' && <button type="button" aria-label={'Remove member '+m.email} className="px-2 py-1 rounded-lg border border-zinc-800 text-rose-300" disabled={live && (!canRemove(m) || roster.saving)} onClick={()=>beginRemoval(m)}>{m.status==='Pending Invite'?'Cancel invite':'Remove'}</button>}</div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {transfer && roster.team?.role === 'owner' && <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><form role="dialog" aria-modal="true" aria-label="Transfer workspace ownership" onSubmit={confirmTransfer} className="w-full max-w-md rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4">
                <h3 className="text-sm font-semibold">Transfer workspace ownership?</h3>
                <p className="text-xs text-zinc-400">The recipient must have an authenticator and cannot own another active workspace. You will become an admin and both accounts will be signed out.</p>
                <label className="text-xs">Enter the recipient email ({transfer.email})<input type="email" value={confirmEmail} onChange={e=>setConfirmEmail(e.target.value)} className="block w-full rounded-lg bg-[#09090b] border border-zinc-800 p-2" required disabled={roster.saving}/></label>
                <label className="text-xs">Authenticator or recovery code<input type="password" autoComplete="one-time-code" value={factor} onChange={e=>setFactor(e.target.value)} maxLength={32} className="block w-full rounded-lg bg-[#09090b] border border-zinc-800 p-2" required disabled={roster.saving}/></label>
                {transferError && <p role="alert" className="text-xs text-rose-300">{transferError}</p>}
                <div className="flex gap-2 justify-end"><button type="button" disabled={roster.saving} onClick={()=>{setTransfer(null);setFactor('');}}>Cancel</button><button type="submit" disabled={roster.saving || confirmEmail.trim().toLowerCase() !== transfer.email.toLowerCase() || factor.length < 6} className="rounded-lg bg-rose-600 text-white px-3 py-2 text-xs">Confirm transfer</button></div>
              </form></div>}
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

function WorkspaceLifecycle({inventory, workspaceId, busy, onChange}) {
  const [name, setName] = useState('');
  const [deleting, setDeleting] = useState(false);
  const [confirmation, setConfirmation] = useState('');
  const [message, setMessage] = useState('');
  const [saving, setSaving] = useState(false);
  // Keep the same request ID through ambiguous retries with the same name.
  const attempt = useRef(null);
  const pending = useRef(false);
  const membership = inventory.memberships.find(row => row.account_id === workspaceId);
  const canCreate = inventory.status === 'ready' && !inventory.memberships.some(row => row.role === 'owner');
  const canDelete = membership?.role === 'owner';
  if (!canCreate && !canDelete) return null;
  async function create(event) {
    event.preventDefault();
    if (!canCreate || busy || pending.current || !name.trim()) return;
    if (!attempt.current || attempt.current.name !== name.trim()) attempt.current = {name:name.trim(), request_id:crypto.randomUUID()};
    pending.current = true;setSaving(true);setMessage('');
    try {
      const result = await liveRequest('/api/control/workspaces', {method:'POST',body:JSON.stringify(attempt.current)});
      const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
      if (!uuid.test(result?.account_id ?? '') || !uuid.test(result?.project_id ?? '')) throw new Error('Workspace creation was not confirmed.');
      setName('');attempt.current=null;onChange();
    } catch (error) {setMessage(error.message);}
    finally {pending.current=false;setSaving(false);}
  }
  async function retire(event) {
    event.preventDefault();
    if (!canDelete || busy || pending.current || confirmation !== membership.account_name) return;
    pending.current=true;setSaving(true);setMessage('');
    try {
      const result = await liveRequest('/api/workspaces/'+encodeURIComponent(workspaceId), {method:'DELETE',body:JSON.stringify({confirmation_name:confirmation})});
      if (result !== null) throw new Error('Workspace deletion was not confirmed.');
      setDeleting(false);setConfirmation('');onChange();
    } catch(error) {setMessage(error.message);}
    finally {pending.current=false;setSaving(false);}
  }
  return <section className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3">
    <h2 className="text-sm font-semibold">Workspace management</h2>
    <p className="text-xs text-zinc-400">Workspace membership and settings apply to both environments; projects and delivery data remain separate.</p>
    {canCreate && <p className="text-xs text-zinc-400">Creating a workspace also creates its default Production project. Testing projects are created separately.</p>}
    {canCreate && <form onSubmit={create} className="flex flex-wrap gap-2"><input aria-label="New workspace name" value={name} onChange={e=>setName(e.target.value)} maxLength={120} required disabled={saving||busy} className="bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-xs"/><button disabled={saving||busy||!name.trim()} className="rounded-lg bg-indigo-600 text-white px-3 py-2 text-xs">Create workspace</button></form>}
    {canDelete && <button type="button" disabled={saving||busy} onClick={()=>{setDeleting(true);setConfirmation('');setMessage('');}} className="rounded-lg border border-rose-800 text-rose-300 px-3 py-2 text-xs">Delete workspace</button>}
    {deleting && canDelete && <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><form role="dialog" aria-modal="true" aria-label="Delete workspace" onSubmit={retire} className="w-full max-w-md rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"><h3 className="text-sm font-semibold">Delete workspace?</h3><p className="text-xs text-zinc-400">This retires the workspace in both environments, not your account. Pending payments, refunds or delivery allocations must be settled first.</p><label className="text-xs">Type the exact workspace name: {membership.account_name}<input value={confirmation} onChange={e=>setConfirmation(e.target.value)} maxLength={120} required disabled={saving||busy} className="block w-full bg-[#09090b] border border-zinc-800 rounded-lg p-2"/></label>{message && <p role="alert" className="text-xs text-rose-300">{message}</p>}<div className="flex justify-end gap-2"><button type="button" disabled={saving} onClick={()=>{setDeleting(false);setMessage('');}}>Cancel</button><button disabled={saving||busy||confirmation!==membership.account_name} className="rounded-lg bg-rose-600 text-white px-3 py-2 text-xs">Confirm workspace deletion</button></div></form></div>}
    {!deleting && message && <p role="alert" className="text-xs text-rose-300">{message}</p>}
  </section>;
}
