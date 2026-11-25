import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";
import Link from "next/link";

import { PublicShell } from "@/components/public-shell";
import { StatusProbe } from "@/components/status-probe";
import { IncidentHistory } from "@/components/incident-history";
import "./status.css";

export const metadata: Metadata = publicMetadata(
  "Service status",
  "See the current Hookstride API and delivery pipeline health check. Point-in-time status, not a historical uptime guarantee.",
  "/status",
);

export default function StatusPage() {
  return (
    <PublicShell>
      <main id="main" className="status-page">
        <div className="container status-page-content">
          <span className="eyebrow">SERVICE STATUS</span>
          <h1>Hookstride service status</h1>
          <p className="status-page-lead">
            The latest checks of event acceptance and delivery availability.
            This is not a guarantee that every destination is reachable.
          </p>
          <section className="status-explainer" aria-labelledby="production-status-title">
            <h2 id="production-status-title">Independent production status</h2>
            <p>
              View production uptime, incident updates and scheduled maintenance
              on our independently hosted status page. The checks below reflect
              the API connected to this website.
            </p>
            <div className="status-page-links">
              <a href="https://hookstride.betteruptime.com/">
                View production status and incidents →
              </a>
            </div>
          </section>
          <StatusProbe />
          <IncidentHistory />
          <section className="status-explainer" aria-labelledby="status-meaning">
            <h2 id="status-meaning">What this check tells you</h2>
            <p>
              Operational means the service checks needed for event acceptance
              and delivery passed at the displayed check time. Database checks
              may use an earlier sample between scheduled probes. Individual
              receiving applications may still fail or respond slowly.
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
