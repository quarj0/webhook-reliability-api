import { DashboardTelemetryPanel, DashboardOutcomeChart, DashboardTimeRange } from "../dashboard-telemetry";

export function SandboxAnalytics({ buckets, range, onChange, onInspect }) {
  const totals = buckets.reduce((sum, bucket) => ({
    delivered: sum.delivered + bucket.delivered,
    pending: sum.pending + bucket.pending,
    failed: sum.failed + bucket.failed,
  }), { delivered: 0, pending: 0, failed: 0 });
  return <section className="space-y-4" aria-label="Delivery Analytics">
    <DashboardTelemetryPanel title="Delivery Throughput & Outcomes"
      description="Counts reflect simulated events saved in this project."
      actions={<DashboardTimeRange current={range} onChange={onChange} />}
      footer={<button type="button" onClick={onInspect}>Open Delivery Inspector</button>}>
      <DashboardOutcomeChart buckets={buckets} />
    </DashboardTelemetryPanel>
    <section className="hs-reference-settings-card">
      <h2>Delivery totals</h2>
      <dl className="grid grid-cols-3 gap-3 text-xs">
        {Object.entries(totals).map(([name, value]) => <div key={name}><dt className="capitalize">{name}</dt><dd>{value.toLocaleString()}</dd></div>)}
      </dl>
      <p>Network timing stages are unavailable in Test Mode because no network calls are made.</p>
    </section>
  </section>;
}
