import Link from "next/link";
import { deliveryTimingStages, type DeliveryMetrics } from "@/lib/delivery-metrics";

export function DeliveryTiming({ metrics }: { metrics: DeliveryMetrics | null }) {
  const stages = metrics ? deliveryTimingStages(metrics) : [];
  return (
    <section className="workspace-card" aria-labelledby="delivery-timing-heading">
      <div className="workspace-card-head">
        <div>
          <h2 id="delivery-timing-heading">Delivery timing</h2>
          <p className="workspace-muted">Attempt averages for the selected UTC reporting window.</p>
        </div>
        <Link className="workspace-button workspace-button-alt" href="/docs#delivery-recovery">
          Measurement guide
        </Link>
      </div>
      {stages.some((stage) => stage.mean !== null) ? (
        <dl className="delivery-health-grid">
          {stages.map((stage) => (
            <div key={stage.name}>
              <dt>{stage.name}</dt>
              <dd>{stage.mean === null ? "—" : stage.mean.toLocaleString(undefined, {
                minimumFractionDigits: 1, maximumFractionDigits: 2,
              }) + " ms"}</dd>
              <p className="workspace-muted">{stage.detail}</p>
              {stage.samples !== null && (
                <p className="workspace-muted">
                  {stage.samples.toLocaleString()} measured {stage.samples === 1 ? "attempt" : "attempts"}
                </p>
              )}
            </div>
          ))}
        </dl>
      ) : (
        <p role="status" className="workspace-muted">
          Detailed timing measurements are not available for this reporting window.
        </p>
      )}
      <p className="workspace-muted">
        These measurements describe separate delivery stages, not event acceptance
        latency or service uptime. Do not add the averages; the sample groups may differ.
        A dash means a measurement is unavailable, not zero milliseconds.
      </p>
    </section>
  );
}
