"use client";

import { useId, type FormEventHandler, type ReactNode } from "react";
import styles from "./dashboard-workspace-panels.module.css";

export const workspaceAssignableRoles = [
  ["viewer", "Viewer — read only"],
  ["contributor", "Contributor — test events"],
  ["developer", "Developer — manage integrations"],
  ["admin", "Admin — manage team"],
] as const;

export function DashboardWorkspacePanel({ title, description, children }: {
  title: string; description?: string; children: ReactNode;
}) {
  const heading = useId();
  return <section className={styles.panel} aria-labelledby={heading}>
    <header><h2 id={heading}>{title}</h2>{description && <p>{description}</p>}</header>
    {children}
  </section>;
}

export function DashboardWorkspaceProfile({ name, onNameChange, onSave, disabled, message, details, lifecycle }: {
  name: string; onNameChange?: (name: string) => void; onSave?: FormEventHandler<HTMLFormElement>;
  disabled?: boolean; message?: string; details: { caption: string; value: ReactNode }[];
  lifecycle?: ReactNode;
}) {
  const input = useId();
  return <DashboardWorkspacePanel title="Organization Profile">
    <form className={styles.fields} onSubmit={onSave}>
      <label htmlFor={input}>Workspace Name</label>
      <div className={styles.inline}>
        <input id={input} value={name} onChange={event => onNameChange?.(event.target.value)}
          required maxLength={120} readOnly={!onNameChange} />
        <button className={styles.primary} type="submit" disabled={!onSave || disabled}>Save changes</button>
      </div>
      {message && <p className={styles.hint} role="status">{message}</p>}
    </form>
    <dl className={styles.facts}>
      {details.map(item => <div key={item.caption}><dt>{item.caption}</dt><dd>{item.value}</dd></div>)}
    </dl>
    {lifecycle && <div className={styles.lifecycle}>{lifecycle}</div>}
  </DashboardWorkspacePanel>;
}

export function DashboardWorkspaceInvite({ email = "", role = "viewer", roles = workspaceAssignableRoles, busy, unavailable, simulated, onEmailChange, onRoleChange, onInvite }: {
  email?: string; role?: string; roles?: readonly (readonly [string, string])[]; busy?: boolean;
  unavailable?: string; simulated?: boolean; onEmailChange?: (value: string) => void;
  onRoleChange?: (value: string) => void; onInvite?: FormEventHandler<HTMLFormElement>;
}) {
  const blocked = Boolean(unavailable || !onInvite || busy);
  return <DashboardWorkspacePanel title="Invite Team Collaborator">
    <form className={styles.fields} onSubmit={onInvite}>
      <label>Email address
        <input name="email" type="email" required maxLength={150} value={email}
          placeholder="colleague@company.com" autoComplete="email" disabled={blocked}
          onChange={event => onEmailChange?.(event.target.value)} />
      </label>
      <div className={styles.inviteFields}>
        <label>Workspace role
          <select name="role" required value={role} disabled={blocked}
            onChange={event => onRoleChange?.(event.target.value)}>
            {roles.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select>
        </label>
        <button className={styles.primary} type="submit" disabled={blocked}>
          {busy ? "Sending…" : "Send Workspace Invite"}
        </button>
      </div>
      <p className={styles.hint} role={unavailable ? "status" : undefined}>
        {unavailable ?? (simulated ? "Test Mode invitations do not send email." : "Invitations are sent by email and expire automatically.")}
      </p>
    </form>
  </DashboardWorkspacePanel>;
}

export type DashboardWorkspaceMember = {
  id: string; name?: string; email: string; role: string; access: string;
  mfa: ReactNode; status: ReactNode; actions: ReactNode;
};

export function DashboardWorkspaceRoster({ members }: { members: DashboardWorkspaceMember[] }) {
  return <DashboardWorkspacePanel title="Members">
    <div className={styles.scroll}>
      <table className={styles.table} aria-label="Workspace members">
        <thead><tr>
          {["Member", "Role", "Project Access", "MFA", "Status", "Actions"].map(label => <th key={label} scope="col">{label}</th>)}
        </tr></thead>
        <tbody>{members.length ? members.map(member => <tr key={member.id}>
          <td>{member.name && <strong>{member.name}</strong>}<span className={styles.email}>{member.email}</span></td>
          <td>{member.role}</td><td>{member.access}</td><td>{member.mfa}</td><td>{member.status}</td><td>{member.actions}</td>
        </tr>) : <tr><td colSpan={6}>No members yet.</td></tr>}</tbody>
      </table>
    </div>
  </DashboardWorkspacePanel>;
}

export type DashboardWorkspaceInvitation = {
  id: string; email: string; role: string; expires: ReactNode; actions: ReactNode;
};

export function DashboardWorkspaceInvitations({ invitations }: { invitations: DashboardWorkspaceInvitation[] }) {
  return <DashboardWorkspacePanel title="Pending invitations" description="Invitations that have not been accepted yet.">
    {invitations.length ? <div className={styles.scroll}>
      <table className={styles.table} aria-label="Pending workspace invitations">
        <thead><tr>{["Invitee", "Role", "Expires", "Actions"].map(label => <th key={label} scope="col">{label}</th>)}</tr></thead>
        <tbody>{invitations.map(invite => <tr key={invite.id}>
          <td><span className={styles.email}>{invite.email}</span></td><td>{invite.role}</td><td>{invite.expires}</td><td>{invite.actions}</td>
        </tr>)}</tbody>
      </table>
    </div> : <p className={styles.hint}>No pending invitations. Your next teammate will appear here.</p>}
  </DashboardWorkspacePanel>;
}
