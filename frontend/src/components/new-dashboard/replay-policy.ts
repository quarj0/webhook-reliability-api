export type ReplayPlan = string;
type Endpoint = { id: string; status: string; circuitState: string; autoReplay?: { enabled: boolean; mode: string; maxAttempts: number; windowHours: number } };
type Attempt = { attempt: number; timestamp: string; status: number; durationMs: number; note: string };
type Delivery = { id: string; destinationId: string; status: string; httpCode: number; latencyMs: number; timestamp: string; relativeTime: string; attempts: Attempt[]; autoReplayCount?: number };
export function replayEntitlements(plan: ReplayPlan) {
  return { automatic: plan === 'flex' || plan === 'team', bulk: plan === 'flex' || plan === 'team' };
}
export function canReplay(event: Delivery, endpoints: Endpoint[]) {
  const endpoint = endpoints.find(ep => ep.id === event.destinationId);
  return !!endpoint && endpoint.status === 'Active' && endpoint.circuitState === 'Closed';
}
export function recoverPreviewEvents<T extends Delivery>(events: T[], endpoints: Endpoint[], mode: 'manual' | 'bulk' | 'scheduled' | 'on-recovery', now: number, target?: string): T[] {
  let changed = false;
  const next = events.map(event => {
    const ep = endpoints.find(item => item.id === event.destinationId);
    if (!ep || !canReplay(event, endpoints)) return event;
    if (mode === 'manual' ? event.id !== target : !['Failed / DLQ', 'Retrying'].includes(event.status)) return event;
    if (mode === 'on-recovery' && ep.id !== target) return event;
    const automatic = mode === 'on-recovery' || mode === 'scheduled';
    if (automatic) {
      const policy = ep.autoReplay;
      const age = now - Date.parse(event.timestamp);
      if (!policy?.enabled || policy.mode !== mode || !Number.isFinite(age) || age < 0 || age > policy.windowHours * 3600000 || (event.autoReplayCount || 0) >= policy.maxAttempts) return event;
    }
    changed = true;
    return { ...event, status: 'Delivered', httpCode: 200, latencyMs: 94, relativeTime: 'just now', autoReplayCount: (event.autoReplayCount || 0) + (automatic ? 1 : 0), attempts: [...event.attempts, { attempt: event.attempts.length + 1, timestamp: new Date(now).toISOString(), status: 200, durationMs: 94, note: (automatic ? 'Automatic recovery' : mode === 'bulk' ? 'Bulk replay' : 'Manual replay') + ' — simulated HTTP 200' }] };
  });
  return changed ? next : events;
}
