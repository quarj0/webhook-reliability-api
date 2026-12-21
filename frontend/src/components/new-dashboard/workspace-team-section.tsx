/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { StatusPill } from './ui-primitives';
import { PlanUpgradeNotice, usePlanRestriction } from './plan-upgrade';
import { useLiveWorkspaceTeam } from './use-live-workspace-team';
import { WorkspaceSAMLSettings } from './workspace-saml-settings';

export function WorkspaceTeamSection({
  workspaceNameInput, setWorkspaceNameInput, triggerToast, onSaveWorkspace,
  canRenameWorkspace, workspaceSaving, activeWorkspaceTeamId,
  live, workspace, inviteEmail, setInviteEmail, userAccount, teamMembers,
  setTeamMembers, inviteRole, setInviteRole, setMemberToRemove,
}) {
  const roster = useLiveWorkspaceTeam(live ? activeWorkspaceTeamId : null);
  const inviteLocked = usePlanRestriction("team_invitations", live && roster.team?.canInvite === false ? false : undefined);
  const rows = live ? [...(roster.team?.members ?? []).map((row) => ({ ...row, status: 'Active' })),
    ...(roster.team?.invitations ?? []).map((row) => ({ ...row, status: 'Pending Invite' }))].map((row) => ({
    ...row,
    role: row.role[0].toUpperCase() + row.role.slice(1),
    name: row.email,
    projectAccess: '—',
  })) : teamMembers;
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
                  <PlanUpgradeNotice feature="team_invitations" included={live && roster.team?.canInvite === false ? false : undefined} />
                  {live && !inviteLocked && !roster.team?.canInvite && <p className="text-xs text-zinc-400">{roster.loading ? "Checking invitation access…" : "Workspace invitation access is not available."}</p>}
                </div>
              </div>

              {live && roster.team?.role === 'owner' && <WorkspaceSAMLSettings key={roster.team.id} team={roster.team} />}
              <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
                <fieldset disabled={live} className="contents">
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
                        <td className="py-3 px-4 font-mono text-indigo-300">{m.role === 'Owner' ? m.role : <select aria-label={'Role for '+m.email} value={m.role} className="rounded-lg border border-zinc-800 bg-[#09090b] p-1.5 text-xs" onChange={e=>{const role=e.target.value;setTeamMembers(prev=>prev.map(member=>member.id===m.id&&member.role!=='Owner'?{...member,role}:member));}}><option>Admin</option><option>Developer</option>{m.role === 'Contributor' && <option>Contributor</option>}<option>Viewer</option></select>}</td>
                        <td className="py-3 px-4 text-zinc-400">{m.projectAccess}</td>
                        <td className="py-3 px-4 font-mono">
                          {live ? '—' : m.mfaEnabled ? (
                            <span className="text-emerald-400">TOTP Enabled</span>
                          ) : (
                            <span className="text-zinc-500">Not Enrolled</span>
                          )}
                        </td>
                        <td className="py-3 px-4 text-right">
                          <div className="flex flex-wrap justify-end items-center gap-2"><StatusPill status={m.status} />{m.role !== 'Owner' && <button type="button" aria-label={'Remove member '+m.email} className="px-2 py-1 rounded-lg border border-zinc-800 text-rose-300" onClick={()=>setMemberToRemove(m)}>{m.status==='Pending Invite'?'Cancel invite':'Remove'}</button>}</div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                </fieldset>
              </div>
            </div>
  );
}
