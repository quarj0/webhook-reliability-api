import { DashboardAnalytics } from "../dashboard-analytics";

export function SandboxAnalytics({ buckets, range, onChange, onInspect, canUseExtendedWindow = true }) {
  const totals = buckets.reduce((sum, bucket) => ({
    delivered: sum.delivered + bucket.delivered,
    pending: sum.pending + bucket.pending,
    failed: sum.failed + bucket.failed,
  }), { delivered: 0, pending: 0, failed: 0 });
  return <DashboardAnalytics buckets={buckets} totals={totals} range={range} onChange={onChange} onInspect={onInspect}
    canUseExtendedWindow={canUseExtendedWindow} description="Simulated outcomes grouped by acceptance time (UTC)." />;
}
