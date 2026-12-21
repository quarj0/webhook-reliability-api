/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { ApiKeysSection } from './api-keys-section';
import { LiveKeys } from './live-dashboard-api';
import { LiveAccountMfa } from './live-account-mfa';

export function SecuritySection({
  live, authenticated, scope, activeProjectId, activeEnvironment, apiKeys, setApiKeys,
  mfaEnabled, setMfaEnabled, ssrfProtection, setSsrfProtection,
  payloadRedaction, setPayloadRedaction,
}) {
  return (
                  <div className="space-y-6">
                    {live ? (
                      <LiveKeys key={scope} projectId={activeProjectId} />
                    ) : (
                      <ApiKeysSection
                        key={scope}
                        environment={activeEnvironment}
                        projectId={activeProjectId}
                        apiKeys={apiKeys}
                        setApiKeys={setApiKeys}
                      />
                    )}

                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                      <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3 text-xs">
                        <h3 className="text-sm font-semibold text-zinc-100">
                          Authentication & MFA
                        </h3>
                        {authenticated ? <LiveAccountMfa /> : (
                        <div className="flex items-center justify-between py-2 border-b border-zinc-800/70">
                          <span className="text-zinc-300">
                            TOTP Authenticator App
                          </span>
                          <button
                            onClick={() => setMfaEnabled((v) => !v)}
                            className={`px-2.5 py-1 rounded font-mono cursor-pointer ${
                              !live && mfaEnabled
                                ? "bg-emerald-500/15 text-emerald-300"
                                : "bg-zinc-800 text-zinc-400"
                            }`}
                          >
                            {mfaEnabled ? "Enabled" : "Disabled"}
                          </button>
                        </div>
                        )}
                        <div className="flex items-center justify-between py-2">
                          <span className="text-zinc-300">
                            Passwordless Email & Google OAuth
                          </span>
                          <span className="font-mono text-emerald-400">
                            {live ? "—" : "Active"}
                          </span>
                        </div>
                      </div>

                      <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3 text-xs">
                        <h3 className="text-sm font-semibold text-zinc-100">
                          Delivery Network Hardening
                        </h3>
                        <div className="flex items-center justify-between py-2 border-b border-zinc-800/70">
                          <span className="text-zinc-300">
                            SSRF & Private-Network Blocklist
                          </span>
                          <button
                            disabled={live}
                            onClick={() => setSsrfProtection((v) => !v)}
                            className={`px-2.5 py-1 rounded font-mono cursor-pointer ${
                              !live && ssrfProtection
                                ? "bg-emerald-500/15 text-emerald-300"
                                : "bg-zinc-800 text-zinc-400"
                            }`}
                          >
                            {live ? "—" : ssrfProtection ? "Enforced" : "Off"}
                          </button>
                        </div>
                        <div className="flex items-center justify-between py-2">
                          <span className="text-zinc-300">
                            Sensitive Header & Secret Redaction
                          </span>
                          <button
                            disabled={live}
                            onClick={() => setPayloadRedaction((v) => !v)}
                            className={`px-2.5 py-1 rounded font-mono cursor-pointer ${
                              !live && payloadRedaction
                                ? "bg-emerald-500/15 text-emerald-300"
                                : "bg-zinc-800 text-zinc-400"
                            }`}
                          >
                            {live ? "—" : payloadRedaction ? "Enforced" : "Off"}
                          </button>
                        </div>
                      </div>
                    </div>
                  </div>
  );
}
