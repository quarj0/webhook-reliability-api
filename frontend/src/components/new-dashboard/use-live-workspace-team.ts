'use client';

import { useEffect, useRef, useState } from 'react';
import type { WorkspaceTeam } from '@/lib/workspace-team';
import { liveRequest } from './live-dashboard-api';

type Snapshot = { id: string; team: WorkspaceTeam | null };
const validInviteId = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

export function useLiveWorkspaceTeam(workspaceId: string | null) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [version, setVersion] = useState(0);
  const [pendingId, setPendingId] = useState<string | null>(null);
  const pending = useRef(false);
  const scope = useRef(workspaceId);
  scope.current = workspaceId;
  useEffect(() => {
    if (!workspaceId) return;
    const controller = new AbortController();
    setSnapshot(null);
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

  async function sendInvitation(email: string, rawRole: string) {
    if (!workspaceId || !team?.canInvite || pending.current) return false;
    const role = rawRole.toLowerCase();
    if (!['admin', 'developer', 'viewer'].includes(role) ||
        (role === 'admin' && team.role !== 'owner')) return false;
    pending.current = true;
    setPendingId(workspaceId);
    try {
      const result = await liveRequest('/api/control/workspaces/' + encodeURIComponent(workspaceId) + '/team', {
        method: 'POST',
        body: JSON.stringify({ email, role }),
      });
      if (!result || result.sent !== true || typeof result.id !== 'string' || !validInviteId.test(result.id))
        throw new Error('The server did not confirm the invitation.');
      return scope.current === workspaceId;
    } finally {
      pending.current = false;
      setPendingId(null);
      // A timed-out write can still land; reconcile before accepting another submission.
      if (scope.current === workspaceId) {
        setSnapshot(null);
        setVersion((n) => n + 1);
      }
    }
  }
  return { team, loading: !!workspaceId && !current, saving: !!pendingId, sendInvitation };
}
