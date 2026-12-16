import { useState } from "react";
import { DashboardRouteTabs, dashboardWorkspaceTabs } from "../dashboard-route-tabs";
import { DashboardWorkspaceGrid } from "../dashboard-workspace-grid";

import { StatusPill } from "./primitives";

export function SandboxWorkspace({ workspace, setWorkspace, workspaceNameInput, setWorkspaceNameInput, teamMembers, setTeamMembers, inviteEmail, setInviteEmail, inviteRole, setInviteRole, triggerToast }) {
  const [tab, setTab] = useState("general");
  return (
            <div className="space-y-6">
              <DashboardRouteTabs label="Workspace settings tabs" active={tab} items={dashboardWorkspaceTabs} onChange={setTab} />
              <DashboardWorkspaceGrid profile={tab === "general" &&
                <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4">
                  <h2 className="text-sm font-semibold text-zinc-100">Organization Profile</h2>
                  <div className="space-y-3 text-xs">
                    <div>
                      <label className="text-zinc-400 block mb-1">Workspace Name</label>
                      <div className="flex gap-2">
                        <input
                          type="text"
                          value={workspaceNameInput}
                          onChange={(e) => setWorkspaceNameInput(e.target.value)}
                          className="flex-1 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                        />
                        <button
                          onClick={() => {
                            setWorkspace((w) => ({ ...w, name: workspaceNameInput }));
                            triggerToast('Workspace Updated', 'Organization display name saved.');
                          }}
                          className="px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium cursor-pointer"
                        >
                          Save
                        </button>
                      </div>
                    </div>

                    <div className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 space-y-2">
                      <div className="flex items-center justify-between">
                        <span className="text-zinc-400">Delivery Data Plane</span>
                        <span className="font-mono text-emerald-400">{workspace.dataPlaneStatus}</span>
                      </div>
                      <div className="flex items-center justify-between">
                        <span className="text-zinc-400">Tenant Isolation</span>
                        <span className="font-mono text-zinc-200">{workspace.tenantIsolation}</span>
                      </div>
                      <div className="flex items-center justify-between">
                        <span className="text-zinc-400">Default Protection</span>
                        <span className="font-mono text-indigo-300">Durable Outbox + Optional Auto-Replay</span>
                      </div>
                    </div>
                  </div>
                </div>

                } invitation={
                <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4">
                  <h2 className="text-sm font-semibold text-zinc-100">Invite Team Collaborator</h2>
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      if (!inviteEmail.trim()) return;
                      setTeamMembers((prev) => [
                        ...prev,
                        {
                          id: `mem_${Date.now()}`,
                          name: inviteEmail.split('@')[0],
                          email: inviteEmail.trim(),
                          role: inviteRole,
                          mfaEnabled: false,
                          projectAccess: 'All Projects',
                          status: 'Pending Invite',
                        },
                      ]);
                      setInviteEmail('');
                      triggerToast('Invitation simulated', `Added a mock invitation for ${inviteEmail}. No email was sent.`);
                    }}
                    className="space-y-3 text-xs"
                  >
                    <input
                      type="email"
                      value={inviteEmail}
                      onChange={(e) => setInviteEmail(e.target.value)}
                      placeholder="colleague@company.com"
                      className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100"
                    />
                    <div className="flex gap-2">
                      <select
                        value={inviteRole}
                        onChange={(e) => setInviteRole(e.target.value)}
                        className="bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-200"
                      >
                        <option value="Admin">Role: Admin</option>
                        <option value="Developer">Role: Developer</option>
                        <option value="Viewer">Role: Viewer</option>
                      </select>
                      <button
                        type="submit"
                        className="flex-1 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium cursor-pointer"
                      >
                        Send Workspace Invite
                      </button>
                    </div>
                  </form>
                </div>
              } />

              <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-x-auto">
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500 bg-[#0c0c0e]">
                      <th className="py-2.5 px-4">Member</th>
                      <th className="py-2.5 px-4">Role</th>
                      <th className="py-2.5 px-4">Project Access</th>
                      <th className="py-2.5 px-4">MFA</th>
                      <th className="py-2.5 px-4 text-right">Status</th>
                      <th className="py-2.5 px-4 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-800/70 text-xs">
                    {teamMembers.map((m) => (
                      <tr key={m.id}>
                        <td className="py-3 px-4">
                          <div className="font-medium text-zinc-100">{m.name}</div>
                          <div className="text-zinc-500 font-mono text-[11px]">{m.email}</div>
                        </td>
                        <td className="py-3 px-4 font-mono text-indigo-300">{m.role}</td>
                        <td className="py-3 px-4 text-zinc-400">{m.projectAccess}</td>
                        <td className="py-3 px-4 font-mono">
                          {m.mfaEnabled ? (
                            <span className="text-emerald-400">TOTP Enabled</span>
                          ) : (
                            <span className="text-zinc-500">Not Enrolled</span>
                          )}
                        </td>
                        <td className="py-3 px-4 text-right">
                          <StatusPill status={m.status} />
                        </td>
                        <td className="py-3 px-4 text-right">
                          {m.role !== 'Owner' && <button type="button" className="text-indigo-300" onClick={() => {
                            setTeamMembers(previous => previous.filter(member => member.id !== m.id));
                            triggerToast("Test roster updated", "No real member or invitation was changed.");
                          }}>{m.status === 'Pending Invite' ? 'Revoke invite' : 'Remove member'}</button>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          );
}
