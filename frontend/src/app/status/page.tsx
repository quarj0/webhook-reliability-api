import type { Metadata } from "next";
import Link from "next/link";

import { PublicShell } from "@/components/public-shell";
import { StatusProbe } from "@/components/status-probe";
import { IncidentHistory } from "@/components/incident-history";
import "./status.css";

export const metadata: Metadata = {
  title: "Service status",
  description: "See the current Hookstride API and delivery pipeline health check. Point-in-time status, not a historical uptime guarantee.",
  alternates: { canonical: "/status" },
};

export default function StatusPage() {
  return (
    <PublicShell>
      <main id="main" className="status-page">
        <div className="container status-page-content">
          <span className="eyebrow">SERVICE STATUS</span>
          <h1>Hookstride service status</h1>
          <p className="status-page-lead">
            A current check of event acceptance and delivery availability.
            This is not a guarantee that every destination is reachable.
          </p>
          <StatusProbe />
          <IncidentHistory />
          <section className="status-explainer" aria-labelledby="status-meaning">
            <h2 id="status-meaning">What this check tells you</h2>
            <p>
              Operational means the service checks needed for event acceptance
              and delivery are passing at the time of the probe. Individual
              receiving applications may still fail or respond slowly.
            </p>
            <p>
              These results are a point-in-time check, refreshed on request and
              briefly cached to protect the API. Independently recorded
              history is displayed separately when available and complete
              enough to support an observed-availability percentage. We do
              not calculate availability from browser visits or claim an SLA.
            </p>
          </section>
          <div className="status-page-links">
            <Link href="/docs">Developer documentation →</Link>
            <Link href="/support?topic=technical">Report an incident →</Link>
            <Link href="/how-it-works">How delivery and retries work →</Link>
          </div>
        </div>
      </main>
    </PublicShell>
  );
}
