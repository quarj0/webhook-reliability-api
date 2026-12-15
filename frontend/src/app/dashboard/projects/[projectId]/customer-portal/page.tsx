import Link from "next/link";
import { Layers, Send } from "lucide-react";
import { DashboardUnavailableFeature } from "@/components/dashboard-unavailable-feature";
import { notFound, redirect } from "next/navigation";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export const metadata = { title: "Customer Portal" };

export default async function CustomerPortalPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = await params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const read = await boundedBackendRead(signal => djangoFetch("/control/v2/projects/" + projectId + "/", { signal }, token), async () => true);
  if (read?.status === 401) redirect("/login");
  if (read?.status === 403 || read?.status === 404) notFound();
  if (!read?.ok) return <p className="error" role="alert">Could not load this project.</p>;
  return (
    <div className="workspace-main">
      <header className="workspace-heading"><div>
        <Link href={"/dashboard/projects/" + projectId} className="workspace-back">← Overview</Link>
        <p className="kicker">ROUTING &amp; ENDPOINTS</p>
        <h1>Customer-Facing Webhook Portal</h1>
      </div></header>
      <section className="workspace-card">
        <div className="workspace-card-head"><div>
          <h2><Layers size={17} aria-hidden="true" /> Merchant Webhook Settings</h2>
          <p>Customer portal sessions and subscription controls are not available in this deployment.</p>
        </div><DashboardUnavailableFeature>Customer Portal API</DashboardUnavailableFeature></div>
        <div className="workspace-form-grid hs-disabled-feature-grid">
          <label className="workspace-field">
            <span>Merchant receiving URL</span>
            <input type="url" disabled placeholder="Requires the Customer Portal API" />
          </label>
          <label className="workspace-field">
            <span>Event subscriptions</span>
            <select disabled><option>Requires the Customer Portal API</option></select>
          </label>
          <button className="workspace-button workspace-button-alt" type="button" disabled>
            <Send size={14} aria-hidden="true" /> Send Customer Test Event
          </button>
        </div>
        <Link className="workspace-button workspace-button-alt" href={"/dashboard/projects/" + projectId + "/destinations"}>Manage project destinations</Link>
      </section>
    </div>
  );
}
