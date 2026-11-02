"use client";

import { FormEvent, useState } from "react";
import type { TeamInvitation, TeamMember, TeamResponse } from "@/lib/console-entities";

const roles = ["admin", "developer", "contributor", "viewer"];

export function TeamManager({ initial }: { initial: TeamResponse }) {
  const [members, setMembers] = useState<TeamMember[]>(initial.members);
  const [invitations, setInvitations] = useState<TeamInvitation[]>(initial.invitations);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("developer");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const root = "/api/control/workspaces/" + initial.account.id;

  async function act(route: string, data: Record<string, unknown>) {
    const response = await fetch(route, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    const reply = await response.json() as { detail?: string; id?: string };
    if (!response.ok) throw new Error(reply.detail ?? "Operation failed.");
    return reply;
  }
  async function invite(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError(""); setNotice("");
    try {
      const result = await act(root + "/team", { email, role });
      setInvitations(old => [{
        id: result.id ?? email, email, role,
        expires_at: new Date(Date.now() + 7 * 86400000).toISOString(),
      }, ...old]);
      setEmail(""); setNotice("Invitation email sent.");
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  async function changeMember(member: TeamMember, action: "role" | "remove", nextRole?: string) {
    if (action === "remove" && !window.confirm("Remove this member from the workspace?")) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await act(root + "/members/" + member.id, { action, ...(nextRole ? { role: nextRole } : {}) });
      setMembers(old => action === "remove" ? old.filter(item => item.id !== member.id)
        : old.map(item => item.id === member.id ? { ...item, role: nextRole ?? item.role } : item));
      setNotice(action === "remove" ? "Member removed." : "Role updated.");
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  async function revoke(inviteId: string) {
    setBusy(true); setError(""); setNotice("");
    try {
      await act(root + "/invitations/" + inviteId + "/revoke", {});
      setInvitations(old => old.filter(item => item.id !== inviteId));
      setNotice("Invitation revoked.");
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  return <div className="space-y-8">
    {error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status" className="success">{notice}</p>}
    <section className="panel p-6"><h2 className="mb-4 text-xl font-bold">Invite a teammate</h2>
      <form onSubmit={invite} className="flex flex-wrap items-end gap-3">
        <label className="min-w-56 flex-1"><span className="mb-2 block text-sm">Email</span>
          <input className="field" type="email" required value={email} onChange={event => setEmail(event.target.value)}/></label>
        <label><span className="mb-2 block text-sm">Role</span>
          <select className="field" value={role} onChange={event => setRole(event.target.value)}>
            {roles.filter(r=>r!=="admin" || initial.role==="owner").map(r=><option key={r} value={r}>{r}</option>)}
          </select></label><button className="btn" disabled={busy}>Send invitation</button>
      </form></section>
    <section><h2 className="mb-4 text-xl font-bold">Active members</h2><div className="panel overflow-x-auto">
      <table className="table"><thead><tr><th>Email</th><th>Role</th><th>Actions</th></tr></thead><tbody>
        {members.map(member=><tr key={member.id}><td>{member.email}</td><td>{member.role}</td><td>
          {member.role !== "owner" && (initial.role === "owner" || member.role !== "admin") && <div className="flex items-center gap-3">
            <select className="field max-w-40" aria-label={"Role for " + member.email} disabled={busy}
              value={member.role} onChange={event => void changeMember(member, "role", event.target.value)}>
              {roles.filter(r => r !== "admin" || initial.role === "owner").map(r=><option key={r} value={r}>{r}</option>)}
            </select><button className="text-sm text-rose-300 underline" disabled={busy} onClick={()=>void changeMember(member,"remove")}>Remove</button>
          </div>}</td></tr>)}
      </tbody></table></div></section>
    <section><h2 className="mb-4 text-xl font-bold">Pending invitations</h2><div className="panel overflow-x-auto">
      <table className="table"><thead><tr><th>Email</th><th>Role</th><th>Expires</th><th></th></tr></thead><tbody>
        {invitations.map(invite=><tr key={invite.id}><td>{invite.email}</td><td>{invite.role}</td>
          <td>{new Date(invite.expires_at).toLocaleDateString("en-GB")}</td>
          <td><button className="text-sm text-rose-300 underline" disabled={busy} onClick={()=>void revoke(invite.id)}>Revoke</button></td></tr>)}
        {invitations.length===0&&<tr><td className="muted" colSpan={4}>No outstanding invitations.</td></tr>}
      </tbody></table></div></section>
  </div>;
}
