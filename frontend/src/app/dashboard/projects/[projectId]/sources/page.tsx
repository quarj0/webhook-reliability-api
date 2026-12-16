import Link from "next/link";

import { LiveSourceInventory } from "@/components/live-source-inventory";
import { connectionInventory, inventoryWebhookUrl } from "@/lib/connection-inventory";
import { readConnectionInventory } from "@/lib/read-connection-inventory";

export const metadata = { title: "Sources" };

export default async function SourcesPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = await params;
  const config = await readConnectionInventory(projectId);
  const base = "/dashboard/projects/" + projectId;
  const rows = config && connectionInventory(config.sources, config.destinations, config.routes, config.bindings);
  const counts = new Map<string, number>();
  for (const row of rows ?? []) counts.set(row.source.id, (counts.get(row.source.id) ?? 0) + 1);
  const canManage = config && ["owner", "admin", "developer"].includes(config.project.role ?? "");
  return <div className="workspace-main">
    <header className="workspace-heading">
      <div><p className="kicker">Configure</p><h1>Sources</h1>
        <p>Providers and services that send incoming webhooks.</p></div>
      {canManage && <Link className="workspace-button" href={base + "/incoming"}>Manage sources</Link>}
    </header>
    {!config ? <section className="workspace-card" role="alert">
      <h2>Sources could not be loaded</h2><Link href={base + "/sources"}>Try again</Link>
    </section> : !config.sources.length ? <section className="workspace-card">
      <h2>No sources yet</h2><p>A source gives your provider or service a webhook URL.</p>
      {canManage && <Link href={base + "/connections/new"}>Set up your first source</Link>}
    </section> : <LiveSourceInventory key={projectId} base={base} canManage={Boolean(canManage)}
      sources={config.sources.map(source => ({
        id: source.id, name: source.name, provider: source.provider, routing: source.routing,
        active: source.is_active, connections: counts.get(source.id) ?? 0,
        url: inventoryWebhookUrl(source, process.env.NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN ?? ""),
      }))} />}

  </div>;
}
