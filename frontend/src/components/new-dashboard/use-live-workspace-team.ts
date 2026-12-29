'use client';

import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { WorkspaceTeam } from '@/lib/workspace-team';
import { liveRequest } from './live-dashboard-api';

type Snapshot = { id: string; team: WorkspaceTeam | null };
const validInviteId = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

export function useLiveWorkspaceTeam(workspaceId: string | null) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [version, setVersion] = useState(0);
  const [pendingId, setPendingId] = useState<string | null>(null);
  const pending = useRef(false);
  const mounted = useRef(false);
  const scope = useRef(workspaceId);
  useLayoutEffect(() => {
    mounted.current = true;
    scope.current = workspaceId;
    return () => { mounted.current = false; };
  }, [workspaceId]);
  useEffect(() => {
    if (!workspaceId) return;
    const controller = new AbortController();
    liveRequest('/api/control/workspaces/' + encodeURIComponent(workspaceId) + '/team', {
      signal: controller.signal,
    }).then((data: WorkspaceTeam) => {
      if (!controller.signal.aborted)
        setSnapshot({ id: workspaceId, team: data?.id === workspaceId ? data : null });
    }).catch(() => {
      if (!controller.signal.aborted) setSnapshot({ id: workspaceId, team: null });
    });
    return () => controller.abort();
  }, [workspaceId, version]);
  const current = workspaceId && snapshot?.id === workspaceId ? snapshot : null;
  const team = current?.team ?? null;

  const root = workspaceId ? '/api/control/workspaces/' + encodeURIComponent(workspaceId) : '';
  const member = (id: string) => team?.members.find((row) => row.id === id);
  function canManageMember(id: string) {
    const target = member(id);
    return !!target && target.role !== 'owner' &&
      (team?.role === 'owner' || target.role !== 'admin');
  }
  function canCancelInvitation(id: string) {
    return team?.invitations.some((row) => row.id === id && (team.role === 'owner' || row.role !== 'admin')) === true;
  }

  async function write(path: string, body: object, confirmed: (value: unknown) => boolean) {
    if (!root || pending.current || scope.current !== workspaceId) return false;
    pending.current = true;
    setPendingId(workspaceId);
    try {
      const result = await liveRequest(root + path, {
        method: 'POST',
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(12000),
      });
      if (!confirmed(result)) throw new Error('The server did not confirm the change. Refresh the roster before retrying.');
      return mounted.current && scope.current === workspaceId;
    } catch (error) {
      if (!mounted.current || scope.current !== workspaceId) return false;
      throw error;
    } finally {
      pending.current = false;
      if (mounted.current) setPendingId(null);
      // A timed-out write can still land; reconcile this roster before another submission.
      if (mounted.current && scope.current === workspaceId) {
        setSnapshot(null);
        setVersion((n) => n + 1);
      }
    }
  }

  function sendInvitation(email: string, rawRole: string) {
    const role = rawRole.toLowerCase();
    if (!team?.canInvite || !['admin', 'developer', 'viewer'].includes(role) ||
        (role === 'admin' && team.role !== 'owner')) return false;
    return write('/team', { email, role }, (value) => {
      return confirmedInvitation(value, workspaceId);
    });
  }

  function changeMemberRole(id: string, rawRole: string) {
    const role = rawRole.toLowerCase();
    if (!canManageMember(id) || !['admin', 'developer', 'viewer'].includes(role) ||
        (role === 'admin' && team?.role !== 'owner') || member(id)?.role === role) return false;
    return write('/members/' + encodeURIComponent(id), { action: 'role', role }, isUpdated);
  }

  function removeMember(id: string) {
    if (!canManageMember(id)) return false;
    return write('/members/' + encodeURIComponent(id), { action: 'remove' }, isUpdated);
  }

  function cancelInvitation(id: string) {
    if (!canCancelInvitation(id)) return false;
    return write('/invitations/' + encodeURIComponent(id) + '/revoke', {},
      (value) => (value as { revoked?: unknown } | null)?.revoked === true);
  }

  function resendInvitation(id: string) {
    if (!team?.canInvite || !canCancelInvitation(id)) return false;
    return write('/invitations/' + encodeURIComponent(id) + '/resend', {}, (value) => {
      return confirmedInvitation(value, workspaceId, id);
    });
  }
  function transferOwner(id: string, email: string, code: string) {
    const target = member(id);
    if (team?.role !== 'owner' || !target || target.role === 'owner' || target.email.toLowerCase() !== email.trim().toLowerCase() || !code) return false;
    return write('/owner/transfer', {member_id:id, confirm_email:email.trim(), code}, value =>
      (value as {transferred?:unknown} | null)?.transferred === true);
  }
  return {
    team, loading: !!workspaceId && !current, saving: !!pendingId, sendInvitation,
    canManageMember, canCancelInvitation, changeMemberRole, removeMember, cancelInvitation, resendInvitation, transferOwner,
  };
}

function isUpdated(value: unknown) {
  return (value as { updated?: unknown } | null)?.updated === true;
}

function confirmedInvitation(value: unknown, workspaceId: string | null, previousId?: string) {
  const result = value as { sent?: unknown; id?: unknown; workspace_id?: unknown; email_dispatch?: unknown; expires_at?: unknown } | null;
  return result?.sent === true && result.workspace_id === workspaceId &&
    result.email_dispatch === 'provider_accepted' && typeof result.id === 'string' &&
    validInviteId.test(result.id) && result.id !== previousId &&
    typeof result.expires_at === 'string' && Number.isFinite(Date.parse(result.expires_at));
}
