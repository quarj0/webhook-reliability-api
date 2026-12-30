/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';
import { DashboardDate } from "../dashboard-date";

import { Mail, ShieldAlert, ShieldCheck, Trash2 } from 'lucide-react';
import { StatusPill } from './ui-primitives';
import { LiveEmailChange } from './live-email-change';
import { LiveAccountMfa } from './live-account-mfa';
import { BackupPasskeySettings } from '@/components/backup-passkey-settings';

export function AccountSection({
  handleSaveProfileName, authenticated, hideMfa = false, profileNameInput, setProfileNameInput,
  userAccount, handleRequestEmailChange, newEmailInput, setNewEmailInput,
  previewEmailChallenge, handleVerifyNewEmail, setUserAccount, setPreviewEmailChallenge,
  setEmailVerifyCode, emailVerifyCode, handleRevokeSession,
  setDeleteAccountConfirmText, setShowDeleteAccountModal, accountBusy, liveAccount,
}) {
  const profileDisabled = authenticated && (!liveAccount.capabilities.profile || liveAccount.loading || !!accountBusy);
  const deletionDisabled = authenticated && (!liveAccount.capabilities.deletion || !liveAccount.user?.email || liveAccount.loading || !!accountBusy);
  const sessionCount = authenticated ? (liveAccount.sessions === null ? '—' : userAccount.activeSessions.length + (liveAccount.nextPage ? '+' : '')) : userAccount.activeSessions.length;
  return (
    <div className="space-y-6">
              {/* Top Row: Personal Identity & Change Email */}
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                {/* Personal Profile Card */}
                <form
                  onSubmit={handleSaveProfileName}
                  className="min-w-0 p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4 text-xs"
                >
                  <div className="flex items-center justify-between">
                    <div>
                      <h2 className="text-sm font-semibold text-zinc-100">Personal Profile</h2>
                      <p className="text-zinc-400 mt-0.5">
                        Manage your personal identity and sign-in credentials
                      </p>
                    </div>
                    <StatusPill status={authenticated ? "Account" : "Preview"} />
                  </div>

                  <div>
                    <label className="text-zinc-400 block mb-1">Full Name</label>
                    <div className="flex gap-2">
                      <input
                        type="text"
                        required
                        aria-label="Full Name"
                        value={profileNameInput}
                        disabled={profileDisabled}
                        onChange={(e) => setProfileNameInput(e.target.value)}
                        className="min-w-0 flex-1 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100 focus:outline-none focus:border-indigo-500/60"
                      />
                      <button
                        type="submit"
                        disabled={profileDisabled}
                        className="px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium cursor-pointer disabled:opacity-50"
                      >
                        Save
                      </button>
                    </div>
                  </div>

                  <div className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 space-y-2">
                    <div className="flex items-start justify-between gap-3">
                      <span className="text-zinc-400 shrink-0">Account ID</span>
                      <span className="font-mono text-zinc-200 min-w-0 break-all text-right">{userAccount.id || "—"}</span>
                    </div>
                    <div className="flex items-center justify-between">
                      <span className="text-zinc-400">Authentication Method</span>
                      <span className="font-mono text-indigo-300">{userAccount.authProvider}</span>
                    </div>
                    <div className="flex items-center justify-between">
                      <span className="text-zinc-400">Member Since</span>
                      <span className="font-mono text-zinc-300"><DashboardDate value={userAccount.createdAt}/></span>
                    </div>
                  </div>
                </form>

                {/* Change Primary Email Card */}
                <div className="min-w-0 p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4 text-xs">
                  <div className="flex items-center justify-between">
                    <div>
                      <h2 className="text-sm font-semibold text-zinc-100">
                        Primary Email Address
                      </h2>
                      <p className="text-zinc-400 mt-0.5">
                        Used for magic-link authentication, billing receipts, and security alerts
                      </p>
                    </div>
                    <Mail className="w-4 h-4 text-indigo-400 shrink-0" />
                  </div>

                  <div className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 flex items-center justify-between gap-2">
                    <div>
                      <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                        {authenticated ? 'Current Verified Email' : 'Preview email'}
                      </span>
                      <span className="font-mono text-zinc-100 mt-0.5 block break-all">
                        {userAccount.email}
                      </span>
                    </div>
                    <StatusPill status={authenticated ? "Account" : "Preview"} />
                  </div>

                  {authenticated ? (
                    <LiveEmailChange enabled={liveAccount.capabilities.emailChange === true && !liveAccount.loading && !!liveAccount.user?.email && !accountBusy}
                      currentEmail={userAccount.email} onChanged={liveAccount.refresh} />
                  ) : (!previewEmailChallenge || !userAccount.pendingEmail ? (
                    <form onSubmit={handleRequestEmailChange} className="space-y-2.5">
                      <label className="text-zinc-400 block">New Email Address</label>
                      <div className="flex gap-2">
                        <input
                          type="email"
                          required
                          value={newEmailInput}
                          disabled={authenticated}
                          onChange={(e) => setNewEmailInput(e.target.value)}
                          placeholder="new-address@yourdomain.com"
                          className="min-w-0 flex-1 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-100 focus:outline-none focus:border-indigo-500/60"
                        />
                        <button
                          type="submit"
                          disabled={authenticated}
                          className="px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium shrink-0 cursor-pointer disabled:opacity-50"
                        >
                          Send Verification
                        </button>
                      </div>
                    </form>
                  ) : (
                    <form
                      onSubmit={handleVerifyNewEmail}
                      className="p-3.5 rounded-lg bg-amber-500/8 border border-amber-500/30 space-y-3"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-amber-200 font-medium">
                          Confirm change to <span className="font-mono">{userAccount.pendingEmail}</span>
                        </span>
                        <button
                          type="button"
                          onClick={() => { setUserAccount(prev => ({...prev,pendingEmail:''})); setPreviewEmailChallenge(null); setEmailVerifyCode(''); }}
                          className="text-[11px] font-mono text-zinc-400 hover:text-zinc-200 cursor-pointer"
                        >
                          Cancel
                        </button>
                      </div>
                      <div className="flex gap-2">
                        <input aria-label="Verification code"
                          type="text"
                          required
                          maxLength={6}
                          inputMode="numeric"
                          autoComplete="one-time-code"
                          value={emailVerifyCode}
                          onChange={(e) => setEmailVerifyCode(e.target.value)}
                          placeholder="6-digit verification code"
                          className="min-w-0 flex-1 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-100 focus:outline-none focus:border-indigo-500/60"
                        />
                        <button
                          type="submit"
                          className="px-3.5 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-medium shrink-0 cursor-pointer"
                        >
                          Verify & Switch
                        </button>
                      </div>
                      {previewEmailChallenge && <p className="text-xs text-zinc-400">Local preview code: <code data-testid="preview-email-code" className="font-mono text-zinc-200">{previewEmailChallenge.code}</code> (no email sent)</p>}
                    </form>
                  ))}
                </div>
              </div>

              {authenticated && !hideMfa && (
                <section className="rounded-xl border border-zinc-800/90 bg-[#111113] p-5 space-y-3 text-xs">
                  <h2 className="text-sm font-semibold text-zinc-100">Authentication &amp; MFA</h2>
                  <LiveAccountMfa onSessionChanged={liveAccount.refresh} />
                  <BackupPasskeySettings key={liveAccount.status} />
                </section>
              )}

              {/* Active Sessions Card */}
              <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
                <div className="p-4 border-b border-zinc-800/90 flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <ShieldCheck className="w-4 h-4 text-emerald-400" />
                    <div>
                      <h3 className="text-sm font-semibold text-zinc-100">
                        Active Login Sessions ({sessionCount})
                      </h3>
                      <p className="text-xs text-zinc-400 mt-0.5">
                        {authenticated ? 'Active browser login sessions for your account. Only verified public sign-in IPs are shown.' : 'Devices and CLI sessions currently authenticated with your account'}
                      </p>
                    </div>
                  </div>
                </div>
                <div className="divide-y divide-zinc-800/70 text-xs">
                  {authenticated && liveAccount.loading && <p role="status" className="p-4 text-zinc-400">Loading account sessions…</p>}
                  {authenticated && !liveAccount.loading && liveAccount.sessions === null && <p role="status" className="p-4 text-zinc-400">{liveAccount.error || "Login sessions unavailable."} <button type="button" className="underline" onClick={liveAccount.refresh}>Retry</button></p>}
                  {authenticated && !liveAccount.loading && liveAccount.sessions?.length === 0 && <p className="p-4 text-zinc-400">No active login sessions.</p>}
                  {userAccount.activeSessions.map((sess) => (
                    <div
                      key={sess.id}
                      className="p-4 flex flex-wrap items-center justify-between gap-3"
                    >
                      <div>
                        <div className="flex flex-wrap items-center gap-2 break-all">
                          <span className="font-medium text-zinc-100">{sess.device}</span>
                          {sess.current && <StatusPill status="Active" />}
                        </div>
                        <p className="break-all font-mono text-[11px] text-zinc-500 mt-0.5">
                          {sess.ip && <>{sess.currentIpOnly ? "Current IP" : "IP"}: {sess.ip} • </>} {sess.lastActiveAt ? <DashboardDate value={sess.lastActiveAt} fallback="Unknown"/> : sess.lastActive}
                        </p>
                      </div>
                      {!sess.current && (
                        <button
                          type="button"
                          disabled={authenticated && (!!accountBusy || liveAccount.loading)}
                          onClick={() => handleRevokeSession(sess.id)}
                          className="px-3 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-zinc-200 cursor-pointer"
                        >
                          Revoke Session
                        </button>
                      )}
                    </div>
                  ))}
                  {authenticated && liveAccount.nextPage && <div className="p-4"><button type="button" disabled={liveAccount.loading || !!accountBusy} onClick={liveAccount.loadMore} className="px-3 py-1.5 rounded-lg bg-zinc-900 border border-zinc-700 text-zinc-200 disabled:opacity-50">Load more</button></div>}
                </div>
              </div>

              {/* Danger Zone: Delete Account */}
              <div className="min-w-0 p-5 rounded-xl bg-[#111113] border border-rose-500/35 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                <div className="space-y-1 text-xs">
                  <div className="flex items-center gap-2 text-rose-400">
                    <ShieldAlert className="w-4 h-4" />
                    <h3 className="text-sm font-semibold text-zinc-100">
                      Danger Zone — Delete Personal Account
                    </h3>
                  </div>
                  <p className="text-zinc-400 leading-relaxed max-w-2xl">
                    Permanently delete your HookStride user account, revoke all active browser and CLI sessions, and remove access to owned workspaces. This action is irreversible.
                  </p>
                </div>
                <button
                  type="button"
                  disabled={deletionDisabled}
                  onClick={() => {
                    setDeleteAccountConfirmText('');
                    setShowDeleteAccountModal(true);
                  }}
                  className="shrink-0 inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-rose-600 hover:bg-rose-500 text-xs font-medium text-white cursor-pointer"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                  Delete Account
                </button>
              </div>
            </div>
  );
}
