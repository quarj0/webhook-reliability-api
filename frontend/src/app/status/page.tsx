import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";
import Link from "next/link";

import { PublicShell } from "@/components/public-shell";
import { StatusProbe } from "@/components/status-probe";
import { IncidentHistory } from "@/components/incident-history";
import "./status.css";

export const metadata: Metadata = publicMetadata(
  "Service status",
  "Current Hookstride service health, production uptime and incident updates.",
  "/status",
);

export default function StatusPage() {
  return (
    <PublicShell>
      <main id="main" className="status-page">
        <div className="container status-page-content">
          <h1>Hookstride service status</h1>
          <p className="status-page-lead">
            Current service health, uptime and incident updates.
          </p>
          <StatusProbe />
          <section className="status-explainer" aria-labelledby="production-status-title">
            <h2 id="production-status-title">Production status</h2>
            <p>Uptime history, incidents and scheduled maintenance.</p>
            <div className="status-page-links">
              <a href="https://status.hookstride.com/">View status page →</a>
            </div>
          </section>
          <IncidentHistory />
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
