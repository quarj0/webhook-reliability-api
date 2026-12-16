import { useState } from "react";
import { DashboardRouteTabs, dashboardWorkspaceTabs } from "../dashboard-route-tabs";
import { DashboardWorkspaceGrid } from "../dashboard-workspace-grid";
import {
  DashboardWorkspaceInvite, DashboardWorkspaceInvitations, DashboardWorkspacePanel,
  DashboardWorkspaceProfile, DashboardWorkspaceRoster, workspaceAssignableRoles,
} from "../dashboard-workspace-panels";
import { StatusPill } from "./primitives";

const toRoleLabel = value => value.slice(0, 1).toUpperCase() + value.slice(1);
const newExpiry = () => new Date(Date.now() + 7 * 24 * 60 * 60 * 1000).toISOString();

export function SandboxWorkspace({
  workspace, setWorkspace, workspaceNameInput, setWorkspaceNameInput,
  teamMembers, setTeamMembers, inviteEmail, setInviteEmail, inviteRole, setInviteRole,
  triggerToast, canInvite = true,
}) {
  const [tab, setTab] = useState("general");
  const [roleDraft, setRoleDraft] = useState({});

  function rename(event) {
    event.preventDefault();
    const name = workspaceNameInput.trim();
    if (!name || name.length > 120 || name === workspace.name) return;
    setWorkspace(previous => ({ ...previous, name }));
    setWorkspaceNameInput(name);
    triggerToast("Test workspace renamed", "No real workspace was changed.");
  }

  function invite(event) {
    event.preventDefault();
    const email = inviteEmail.trim();
    const role = workspaceAssignableRoles.find(([id]) => id === inviteRole.toLowerCase())?.[0];
    if (!canInvite || !email || email.length > 150 || !role) return;
    if (teamMembers.some(member => member.email.toLowerCase() === email.toLowerCase())) {
      triggerToast("Test teammate already exists", "Remove the mock member or revoke the mock invite before inviting them again.");
      return;
    }
    const pending = {
      id: "mem_" + crypto.randomUUID(), name: email.split("@")[0], email,
      role: toRoleLabel(role), mfaEnabled: false, projectAccess: "All Projects",
      status: "Pending Invite", expiresAt: newExpiry(),
    };
    setTeamMembers(previous => previous.some(member => member.email.toLowerCase() === email.toLowerCase())
      ? previous : [...previous, pending]);
    setInviteEmail("");
    triggerToast("Invitation simulated", "A pending Test Mode invitation was added. No email was sent.");
  }

  function remove(member, pending) {
    if (member.role === "Owner") return;
    const message = pending ? "Revoke this simulated invitation?" : "Remove this simulated teammate?";
    if (!window.confirm(message)) return;
    setTeamMembers(previous => previous.filter(row => row.id !== member.id || row.role === "Owner"));
    triggerToast("Test roster updated", "No real member or invitation was changed.");
  }

  function saveRole(member, role) {
    if (member.role === "Owner" || !workspaceAssignableRoles.some(([id]) => id === role)) return;
    setTeamMembers(previous => previous.map(row => row.id === member.id && row.role !== "Owner"
      ? { ...row, role: toRoleLabel(role) } : row));
    triggerToast("Test role updated", "No real workspace role was changed.");
  }

  function resend(invitation) {
    if (!canInvite || invitation.status !== "Pending Invite") return;
    const expiresAt = newExpiry();
    setTeamMembers(previous => previous.map(row => row.id === invitation.id && row.status === "Pending Invite"
      ? { ...row, expiresAt } : row));
    triggerToast("Invitation resend simulated", "The mock expiry was refreshed. No email was sent.");
  }

  const invitation = <DashboardWorkspaceInvite
    email={inviteEmail} role={inviteRole.toLowerCase()} simulated
    unavailable={canInvite ? undefined : "Team invitations are unavailable on this plan. Team and Flex support invitations."}
    onEmailChange={setInviteEmail} onRoleChange={value => setInviteRole(toRoleLabel(value))}
    onInvite={invite}
  />;
  const profile = <DashboardWorkspaceProfile
    name={workspaceNameInput} onNameChange={setWorkspaceNameInput} onSave={rename}
    disabled={!workspaceNameInput.trim() || workspaceNameInput.trim() === workspace.name}
    details={[
      { caption: "Delivery Data Plane", value: workspace.dataPlaneStatus },
      { caption: "Tenant Isolation", value: workspace.tenantIsolation },
      { caption: "Default Protection", value: "Durable Outbox + Optional Auto-Replay" },
    ]}
    lifecycle={<details><summary>Delete workspace</summary>
      <p>Only the simulated projects and members can be removed individually.</p>
      <button type="button" disabled>Delete workspace</button> · Unavailable
    </details>}
  />;

  return <div className="space-y-6">
    <DashboardRouteTabs label="Workspace settings tabs" active={tab} items={dashboardWorkspaceTabs} onChange={setTab} />
    {tab === "general" ? <DashboardWorkspaceGrid profile={profile} invitation={invitation} /> : invitation}
    <DashboardWorkspaceRoster members={teamMembers.filter(member => member.status !== "Pending Invite").map(member => {
      const selected = roleDraft[member.id] ?? member.role.toLowerCase();
      const actions = member.role === "Owner" ? "Workspace owner" : <div data-workspace-actions="">
        <label className="sr-only" htmlFor={"test-role-" + member.id}>Role for {member.email}</label>
        <select id={"test-role-" + member.id} value={selected}
          onChange={event => setRoleDraft(previous => ({ ...previous, [member.id]: event.target.value }))}>
          {workspaceAssignableRoles.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
        <button type="button" disabled={selected === member.role.toLowerCase()} onClick={() => saveRole(member, selected)}>Save role</button>
        <button type="button" onClick={() => remove(member, false)}>Remove member</button>
      </div>;
      return {
        ...member, access: member.projectAccess, mfa: member.mfaEnabled ? "TOTP Enabled" : "Not Enrolled",
        status: <StatusPill status={member.status} />, actions,
      };
    })} />
    {teamMembers.some(member => member.role !== "Owner" && member.status !== "Pending Invite") &&
      <DashboardWorkspacePanel title="Transfer workspace ownership" description="Ownership transfer with a real authenticator is unavailable in Test Mode.">
        <button type="button" disabled>Transfer workspace ownership</button>
      </DashboardWorkspacePanel>}
    <DashboardWorkspaceInvitations invitations={teamMembers.filter(member => member.status === "Pending Invite").map(invitation => ({
      id: invitation.id, email: invitation.email, role: invitation.role,
      expires: invitation.expiresAt ? new Date(invitation.expiresAt).toLocaleDateString("en-GB", {
        day: "numeric", month: "short", year: "numeric",
      }) : "Not recorded",
      actions: <div data-workspace-actions="">
        <button type="button" onClick={() => remove(invitation, true)}>Revoke invite</button>
        <button type="button" disabled={!canInvite} onClick={() => resend(invitation)}>Resend</button>
      </div>,
    }))} />
  </div>;
}
