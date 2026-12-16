"use client";

import toast from "react-hot-toast";

import { FormEvent, useRef, useState, type ReactNode } from "react";
import { DashboardWorkspaceGrid } from "@/components/dashboard-workspace-grid";
import {
  DashboardWorkspaceInvite, DashboardWorkspaceRoster, DashboardWorkspaceInvitations,
  workspaceAssignableRoles,
} from "@/components/dashboard-workspace-panels";
import { pastedVerification } from "@/lib/pasted-verification";
import type {
  TeamInvitation,
  TeamMember,
  TeamResponse,
} from "@/lib/console-entities";

const nameOf = (role: string) => role.charAt(0).toUpperCase() + role.slice(1);

export function TeamManager({ initial, organization }: { initial: TeamResponse; organization?: ReactNode }) {
  const [members, setMembers] = useState<TeamMember[]>(initial.members);
  const [invitations, setInvitations] = useState<TeamInvitation[]>(
    initial.invitations,
  );
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("viewer");
  const [transferTo, setTransferTo] = useState("");
  const [confirmEmail, setConfirmEmail] = useState("");
  const [mfaCode, setMfaCode] = useState("");
  const [selectedRoles, setSelectedRoles] = useState<Record<string, string>>(
    {},
  );

  const [busy, setBusy] = useState(false);
  const transferSubmitting = useRef(false);
  const canInvite = initial.can_invite !== false;
  const root = "/api/control/workspaces/" + initial.account.id;
  const choices = workspaceAssignableRoles.filter(
    ([value]) => value !== "admin" || initial.role === "owner",
  );

  async function act(route: string, data: Record<string, unknown>) {
    const response = await fetch(route, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    const reply = (await response.json()) as {
      detail?: string;
      id?: string;
      sent?: boolean;
      expires_at?: string;
      transferred?: boolean;
    };
    if (!response.ok) throw new Error(reply.detail || "Operation failed.");
    return reply;
  }
  async function invite(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!email.trim() || busy) return;
    setBusy(true);

    try {
      await act(root + "/team", { email: email.trim(), role });
      // The server, not the browser, determines the invitation expiry date.
      // Refresh the page to show the actual pending invitation from Django.
      window.location.reload();
    } catch (e) {
      toast.error((e as Error).message);
      setBusy(false);
    }
  }
  async function changeMember(member: TeamMember, action: "role" | "remove") {
    if (busy || member.role === "owner") return;
    if (
      action === "remove" &&
      !window.confirm("Remove this teammate's workspace access?")
    )
      return;
    const nextRole = selectedRoles[member.id] || member.role;
    if (action === "role" && nextRole === member.role) return;
    setBusy(true);

    try {
      await act(root + "/members/" + member.id, {
        action,
        ...(action === "role" ? { role: nextRole } : {}),
      });
      setMembers((old) =>
        action === "remove"
          ? old.filter((item) => item.id !== member.id)
          : old.map((item) =>
              item.id === member.id ? { ...item, role: nextRole } : item,
            ),
      );
      toast.success(action === "remove" ? "Member removed." : "Role updated.");
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function revoke(inviteId: string) {
    if (busy || !window.confirm("Revoke this invitation?")) return;
    setBusy(true);

    try {
      await act(root + "/invitations/" + inviteId + "/revoke", {});
      setInvitations((old) => old.filter((item) => item.id !== inviteId));
      toast.success("Invitation revoked.");
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function resend(invite: TeamInvitation) {
    if (busy) return;
    setBusy(true);
    try {
      const reply = await act(
        root + "/invitations/" + invite.id + "/resend",
        {},
      );
      if (!reply.id || !reply.expires_at) {
        throw new Error("Invitation response was incomplete.");
      }
      setInvitations((old) =>
        old.map((item) =>
          item.id === invite.id
            ? { ...item, id: reply.id!, expires_at: reply.expires_at! }
            : item,
        ),
      );
      toast.success("Invitation resent. The previous link no longer works.");
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function transferOwnership(
    event: FormEvent<HTMLFormElement> | null,
    pastedCode?: string,
  ) {
    event?.preventDefault();
    const target = members.find((item) => item.id === transferTo);
    if (
      busy ||
      transferSubmitting.current ||
      !target ||
      target.role === "owner"
    )
      return;
    if (target.email.toLowerCase() !== confirmEmail.trim().toLowerCase()) {
      toast.error("Enter the new owner's exact email address.");
      return;
    }
    transferSubmitting.current = true;
    if (
      !window.confirm(
        "Transfer ownership to " +
          target.email +
          "? Your session will end and you will become an administrator.",
      )
    ) {
      transferSubmitting.current = false;
      return;
    }
    setBusy(true);
    try {
      await act(root + "/owner/transfer", {
        member_id: target.id,
        confirm_email: confirmEmail.trim(),
        code: (pastedCode ?? mfaCode).trim(),
      });
      window.location.assign("/login");
    } catch (e) {
      transferSubmitting.current = false;
      toast.error((e as Error).message);
      setBusy(false);
    }
  }

  const invitePanel = <DashboardWorkspaceInvite
    email={email} role={role} roles={choices} busy={busy}
    unavailable={canInvite ? undefined : "Team invitations are unavailable on this plan. Team and Flex support invitations."}
    onEmailChange={setEmail} onRoleChange={setRole} onInvite={invite}
  />;
  return (
    <div className="workspace-panels">
      {organization ? <DashboardWorkspaceGrid profile={organization} invitation={invitePanel} /> : invitePanel}
      <DashboardWorkspaceRoster members={members.map(member => ({
        id: member.id, email: member.email, role: nameOf(member.role), access: "All projects",
        mfa: <span title="The workspace team API does not expose member MFA status.">Unavailable</span>,
        status: "Member",
        actions: member.role === "owner" ? (
                      <span className="workspace-muted">Workspace owner</span>
                    ) : member.role === "admin" && initial.role !== "owner" ? (
                      <span className="workspace-muted">
                        Owner manages administrators
                      </span>
                    ) : (
                      <div className="workspace-actions workspace-row-actions" data-workspace-actions="">
                        <label className="sr-only" htmlFor={"role-" + member.id}>Role for {member.email}</label>
                        <select
                          id={"role-" + member.id}
                          disabled={busy}
                          value={selectedRoles[member.id] || member.role}
                          onChange={(event) =>
                            setSelectedRoles((old) => ({
                              ...old,
                              [member.id]: event.target.value,
                            }))
                          }
                        >
                          {choices.map(([value, label]) => (
                            <option key={value} value={value}>
                              {label}
                            </option>
                          ))}
                        </select>
                        <button
                          className="workspace-button workspace-button-alt"
                          type="button"
                          disabled={
                            busy ||
                            (selectedRoles[member.id] || member.role) ===
                              member.role
                          }
                          onClick={() => void changeMember(member, "role")}
                        >
                          Save role
                        </button>
                        <button
                          className="workspace-button workspace-button-danger"
                          type="button"
                          disabled={busy}
                          onClick={() => void changeMember(member, "remove")}
                        >
                          Remove member
                        </button>
                      </div>
                    ),
      }))} />
      {initial.role === "owner" &&
        members.some((member) => member.role !== "owner") && (
          <section
            className="workspace-card"
            aria-labelledby="ownership-heading"
          >
            <div className="workspace-card-head">
              <div>
                <h2 id="ownership-heading">Transfer workspace ownership</h2>
                <p>
                  Choose an existing member who has an authenticator. You will
                  become an administrator, and both parties must sign in again.
                </p>
              </div>
            </div>
            <form onSubmit={(event) => void transferOwnership(event)}>
              <div className="workspace-form-grid">
                <label className="workspace-field">
                  <span>New owner</span>
                  <select
                    required
                    disabled={busy}
                    value={transferTo}
                    onChange={(event) => setTransferTo(event.target.value)}
                  >
                    <option value="">Choose a member</option>
                    {members
                      .filter((member) => member.role !== "owner")
                      .map((member) => (
                        <option key={member.id} value={member.id}>
                          {member.email}
                        </option>
                      ))}
                  </select>
                </label>
                <label className="workspace-field">
                  <span>Confirm their email</span>
                  <input
                    type="email"
                    required
                    autoComplete="off"
                    value={confirmEmail}
                    onChange={(event) => setConfirmEmail(event.target.value)}
                    placeholder="newowner@example.com"
                  />
                </label>
                <label className="workspace-field">
                  <span>Fresh authenticator or recovery code</span>
                  <input
                    type="password"
                    required
                    maxLength={32}
                    autoComplete="one-time-code"
                    disabled={busy}
                    value={mfaCode}
                    onPaste={(event) =>
                      pastedVerification(event, "mfa", (value) => {
                        setMfaCode(value);
                        if (transferTo && confirmEmail)
                          void transferOwnership(null, value);
                      })
                    }
                    onChange={(event) => setMfaCode(event.target.value)}
                    placeholder="Enter a fresh code"
                  />
                </label>
              </div>
              <div className="workspace-actions">
                <button
                  type="submit"
                  className="workspace-button workspace-button-danger"
                  disabled={busy || !transferTo || !confirmEmail || !mfaCode}
                >
                  Transfer ownership
                </button>
              </div>
            </form>
          </section>
        )}
      <DashboardWorkspaceInvitations invitations={invitations.map(invite => ({
        id: invite.id, email: invite.email, role: nameOf(invite.role),
        expires: new Date(invite.expires_at).toLocaleDateString("en-GB", {
          day: "numeric", month: "short", year: "numeric",
        }),
        actions: <div className="workspace-actions workspace-row-actions" data-workspace-actions="">
          <button className="workspace-button workspace-button-alt" type="button" disabled={busy}
            onClick={() => void revoke(invite.id)}>Revoke invite</button>
          {canInvite && <button className="workspace-button workspace-button-alt" type="button" disabled={busy}
            onClick={() => void resend(invite)}>Resend</button>}
        </div>,
      }))} />
    </div>
  );
}
