"use client";

import { FormEvent, useState } from "react";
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

export function TeamManager({ initial }: { initial: TeamResponse }) {
  const [members, setMembers] = useState<TeamMember[]>(initial.members);
  const [invitations, setInvitations] = useState<TeamInvitation[]>(
    initial.invitations,
  );
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("viewer");
  const [selectedRoles, setSelectedRoles] = useState<Record<string, string>>(
    {},
  );
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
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
    };
    if (!response.ok) throw new Error(reply.detail || "Operation failed.");
    return reply;
  }
  async function invite(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!email.trim() || busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await act(root + "/team", { email: email.trim(), role });
      // The server, not the browser, determines the invitation expiry date.
      // Refresh the page to show the actual pending invitation from Django.
      window.location.reload();
    } catch (e) {
      setError((e as Error).message);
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
    setError("");
    setNotice("");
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
      setNotice(action === "remove" ? "Member removed." : "Role updated.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function revoke(inviteId: string) {
    if (busy || !window.confirm("Revoke this invitation?")) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await act(root + "/invitations/" + inviteId + "/revoke", {});
      setInvitations((old) => old.filter((item) => item.id !== inviteId));
      setNotice("Invitation revoked.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="workspace-panels">
      {error && (
        <p role="alert" className="inline-error">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="toast">
          {notice}
        </p>
      )}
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
            <button className="workspace-button" disabled={busy} type="submit">
              {busy ? "Sending…" : "Send invitation →"}
            </button>
            <span className="workspace-muted">
              Invitations expire automatically.
            </span>
          </div>
        </form>
      </section>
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
                <th>Member</th>
                <th>Current role</th>
                <th>Manage access</th>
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
                  <th>Invitee</th>
                  <th>Role</th>
                  <th>Expires</th>
                  <th>Action</th>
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
