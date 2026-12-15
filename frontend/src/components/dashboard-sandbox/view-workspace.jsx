
import { StatusPill } from "./primitives";

export function SandboxWorkspace({ workspace, setWorkspace, workspaceNameInput, setWorkspaceNameInput, teamMembers, setTeamMembers, inviteEmail, setInviteEmail, inviteRole, setInviteRole, triggerToast }) {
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
                        <span className="font-mono text-indigo-300">Durable Outbox + Retries</span>
                      </div>
                    </div>
                  </div>
                </div>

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
                      triggerToast('Invitation Sent', `Sent workspace invitation to ${inviteEmail}.`);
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
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          );
}
