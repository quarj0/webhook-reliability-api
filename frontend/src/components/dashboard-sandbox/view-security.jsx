import { useState } from "react";
import { ProjectKeyCreateDialog } from "../project-key-create-dialog";
import { DashboardUnavailableSecurityControls } from "../dashboard-reference-states";

import { StatusPill } from "./primitives";

export function SandboxSecurity({ apiKeys, setApiKeys, mfaEnabled, setMfaEnabled, activeProject, triggerToast }) {
  const [creating, setCreating] = useState(false);
  return (
            <div className="space-y-6">
              <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
                <div className="p-4 border-b border-zinc-800/90 flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h2 className="text-sm font-semibold text-zinc-100">Scoped Project API Keys</h2>
                    <p className="text-xs text-zinc-400 mt-0.5">
                      Authenticate event ingestion and management APIs with least-privilege scopes
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setCreating(true)}
                    className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                  >
                    Generate Key
                  </button>
                  {creating && <ProjectKeyCreateDialog sandbox onClose={() => setCreating(false)}
                    onCreate={({ name, expiresDays, scopes }) => {
                      const suffix = crypto.randomUUID();
                      const expiresAt = new Date();
                      expiresAt.setUTCDate(expiresAt.getUTCDate() + expiresDays);
                      const created = {
                        id: suffix,
                        name,
                        prefix: `demo_key_${suffix.slice(0, 4)}…${suffix.slice(-4)}`,
                        scope: scopes.join(', '),
                        project: activeProject.name,
                        expiresAt: expiresAt.toISOString().slice(0, 10),
                        lastUsed: 'Never',
                        status: 'Active',
                      };
                      setApiKeys(previous => [created, ...previous]);
                      setCreating(false);
                      triggerToast('API Key Created', `Issued "${name}" for ${activeProject.name}.`);
                    }}
                  />}
                </div>

                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500 bg-[#0c0c0e]">
                      <th className="py-2.5 px-4">Label</th>
                      <th className="py-2.5 px-4">Token Prefix</th>
                      <th className="py-2.5 px-4">Scopes</th>
                      <th className="py-2.5 px-4">Expires</th>
                      <th className="py-2.5 px-4 text-right">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-800/70 text-xs">
                    {apiKeys.map((k) => (
                      <tr key={k.id}>
                        <td className="py-3 px-4 font-medium text-zinc-100">{k.name}</td>
                        <td className="py-3 px-4 font-mono text-zinc-300">{k.prefix}</td>
                        <td className="py-3 px-4 font-mono text-[11px] text-indigo-300">{k.scope}</td>
                        <td className="py-3 px-4 font-mono text-zinc-400">{k.expiresAt}</td>
                        <td className="py-3 px-4 text-right">
                          <StatusPill status={k.status} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3 text-xs">
                  <h3 className="text-sm font-semibold text-zinc-100">Authentication & MFA</h3>
                  <div className="flex items-center justify-between py-2 border-b border-zinc-800/70">
                    <span className="text-zinc-300">TOTP Authenticator App</span>
                    <button
                      onClick={() => setMfaEnabled((v) => !v)}
                      className={`px-2.5 py-1 rounded font-mono cursor-pointer ${
                        mfaEnabled ? 'bg-emerald-500/15 text-emerald-300' : 'bg-zinc-800 text-zinc-400'
                      }`}
                    >
                      {mfaEnabled ? 'Enabled' : 'Disabled'}
                    </button>
                  </div>
                  <div className="flex items-center justify-between py-2">
                    <span className="text-zinc-300">Passwordless Email & Google OAuth</span>
                    <span className="font-mono text-emerald-400">Active</span>
                  </div>
                </div>

                <DashboardUnavailableSecurityControls />
              </div>
            </div>
          );
}
