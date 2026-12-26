const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const roles = ['owner', 'admin', 'developer', 'contributor', 'viewer'] as const;
export type TeamRole = (typeof roles)[number];
type TeamRow = { id: string; email: string; role: TeamRole };
export type WorkspaceTeam = {
  id: string;
  role: 'owner' | 'admin';
  canInvite: boolean;
  members: TeamRow[];
  invitations: TeamRow[];
  productionProjectCount?: number;
  selfAuthenticatorEnabled?: boolean;
  selfMembershipId?: string;
};

function record(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}

function readRows(value: unknown, invites: boolean): TeamRow[] | null {
  if (!Array.isArray(value)) return null;
  const result: TeamRow[] = [];
  const ids = new Set<string>();
  for (const row of value) {
    if (!record(row) || typeof row.id !== 'string' || !uuid.test(row.id) ||
        ids.has(row.id) || typeof row.email !== 'string' || !row.email.trim() ||
        !roles.includes(row.role as TeamRole) || (invites && row.role === 'owner'))
      return null;
    ids.add(row.id);
    result.push({ id: row.id, email: row.email, role: row.role as TeamRole });
  }
  return result;
}

export function parseWorkspaceTeam(value: unknown, id: string): WorkspaceTeam | null {
  if (!record(value) || !record(value.account) || value.account.id !== id ||
      (value.role !== 'owner' && value.role !== 'admin')) return null;
  const members = readRows(value.members, false);
  const invitations = readRows(value.invitations, true);
  if (!members || !invitations) return null;
  const projectAccess = value.production_project_access;
  const count = record(projectAccess) && projectAccess.model === "workspace_membership"
    ? projectAccess.project_count : null;
  const self = value.current_member;
  const verifiedSelf = record(self) && typeof self.membership_id === "string" &&
    typeof self.authenticator_enabled === "boolean" &&
    members.some(row => row.id === self.membership_id && row.role === value.role)
    ? { selfMembershipId: self.membership_id, selfAuthenticatorEnabled: self.authenticator_enabled }
    : {};
  return { id, role: value.role, canInvite: value.can_invite === true, members, invitations,
    ...(typeof count === "number" && Number.isSafeInteger(count) && count >= 0
      ? { productionProjectCount: count } : {}),
    ...verifiedSelf,
  };
}
