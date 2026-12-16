"use client";

import toast from "react-hot-toast";

import { FormEvent, useRef, useState, type ReactNode } from "react";
import { DashboardWorkspaceGrid } from "@/components/dashboard-workspace-grid";
import { pastedVerification } from "@/lib/pasted-verification";
import type {
  TeamInvitation,
  TeamMember,
  TeamResponse,
} from "@/lib/console-entities";

const roles = [
  ["viewer", "Viewer — read only"],
  ["contributor", "Contributor — test events"],
  ["developer", "Developer — manage integrations"],
  ["admin", "Admin — manage team"],
] as const;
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
  const choices = roles.filter(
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

  const invitePanel = canInvite ? (
        <section className="workspace-card" aria-labelledby="invite-heading">
          <div className="workspace-card-head">
            <div>
              <h2 id="invite-heading">Invite a teammate</h2>
              <p>Each person receives an invitation to their email address.</p>
            </div>
            <span className="workspace-badge">Secure invitation</span>
          </div>
          <form onSubmit={invite}>
            <div className="workspace-form-grid">
              <label className="workspace-field">
                <span>Email address</span>
                <input
                  name="email"
                  type="email"
                  maxLength={150}
                  autoComplete="email"
                  placeholder="teammate@company.com"
                  required
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                />
              </label>
              <label className="workspace-field">
                <span>Workspace role</span>
                <select
                  name="role"
                  required
                  value={role}
                  onChange={(event) => setRole(event.target.value)}
                >
                  {choices.map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <div className="workspace-actions">
              <button
                className="workspace-button"
                disabled={busy}
                type="submit"
              >
                {busy ? "Sending…" : "Send invitation →"}
              </button>
              <span className="workspace-muted">
                Invitations expire automatically.
              </span>
            </div>
          </form>
        </section>
      ) : (
        <section className="workspace-card">
          <h2>Team invitations</h2>
          <p>Team and Flex workspaces can invite new members.</p>
        </section>
      );
  return (
    <div className="workspace-panels">
      {organization ? <DashboardWorkspaceGrid profile={organization} invitation={invitePanel} /> : invitePanel}
      <section className="workspace-card" aria-labelledby="member-heading">
        <div className="workspace-card-head">
          <div>
            <h2 id="member-heading">Members</h2>
            <p>Role changes take effect immediately.</p>
          </div>
        </div>
        <div className="workspace-scroll">
          <table className="workspace-table">
            <thead>
              <tr>
                <th scope="col">Member</th>
                <th scope="col">Current role</th>
                <th scope="col">Manage access</th>
              </tr>
            </thead>
            <tbody>
              {members.map((member) => (
                <tr key={member.id}>
                  <td>
                    <strong>{member.email}</strong>
                  </td>
                  <td>
                    <span className="workspace-badge">
                      {nameOf(member.role)}
                    </span>
                  </td>
                  <td>
                    {member.role === "owner" ? (
                      <span className="workspace-muted">Workspace owner</span>
                    ) : member.role === "admin" && initial.role !== "owner" ? (
                      <span className="workspace-muted">
                        Owner manages administrators
                      </span>
                    ) : (
                      <div className="workspace-actions workspace-row-actions">
                        <label
                          className="sr-only"
                          htmlFor={"role-" + member.id}
                        >
                          Role
                        </label>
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
                          Remove
                        </button>
                      </div>
                    )}
                  </td>
                </tr>
              ))}
              {members.length === 0 && (
                <tr>
                  <td colSpan={3}>No members yet.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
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
      <section className="workspace-card" aria-labelledby="invitations-heading">
        <div className="workspace-card-head">
          <div>
            <h2 id="invitations-heading">Pending invitations</h2>
            <p>Invitations that haven&apos;t been accepted yet.</p>
          </div>
        </div>
        {invitations.length ? (
          <div className="workspace-scroll">
            <table className="workspace-table">
              <thead>
                <tr>
                  <th scope="col">Invitee</th>
                  <th scope="col">Role</th>
                  <th scope="col">Expires</th>
                  <th scope="col">Action</th>
                </tr>
              </thead>
              <tbody>
                {invitations.map((invite) => (
                  <tr key={invite.id}>
                    <td>{invite.email}</td>
                    <td>{nameOf(invite.role)}</td>
                    <td>
                      {new Date(invite.expires_at).toLocaleDateString("en-GB", {
                        day: "numeric",
                        month: "short",
                        year: "numeric",
                      })}
                    </td>
                    <td>
                      <button
                        className="workspace-button workspace-button-alt"
                        disabled={busy}
                        type="button"
                        onClick={() => void revoke(invite.id)}
                      >
                        Revoke invite
                      </button>
                      {canInvite && (
                        <button
                          className="workspace-button workspace-button-alt"
                          disabled={busy}
                          type="button"
                          onClick={() => void resend(invite)}
                        >
                          Resend
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="workspace-empty">
            No pending invitations. Your next teammate will appear here.
          </div>
        )}
      </section>
    </div>
  );
}
