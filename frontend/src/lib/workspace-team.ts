const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const roles = ['owner', 'admin', 'developer', 'contributor', 'viewer'] as const;
export type TeamRole = (typeof roles)[number];
type TeamRow = { id: string; email: string; role: TeamRole; name?: string; mfaEnabled?: boolean };
export type WorkspaceTeam = {
  id: string;
  role: 'owner' | 'admin';
  canInvite: boolean;
  members: TeamRow[];
  invitations: TeamRow[];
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
    result.push({ id: row.id, email: row.email, role: row.role as TeamRole,
      ...(!invites && typeof row.name === 'string' ? {name:row.name.trim()} : {}),
      ...(!invites && typeof row.totp_enabled === 'boolean' ? {mfaEnabled:row.totp_enabled} : {}),
    });
  }
  return result;
}

export function parseWorkspaceTeam(value: unknown, id: string): WorkspaceTeam | null {
  if (!record(value) || !record(value.account) || value.account.id !== id ||
      (value.role !== 'owner' && value.role !== 'admin')) return null;
  const members = readRows(value.members, false);
  const invitations = readRows(value.invitations, true);
  if (!members || !invitations) return null;
  return { id, role: value.role, canInvite: value.can_invite === true, members, invitations };
}
