import Link from "next/link";
import { notFound } from "next/navigation";

import { InventoryUrlCopy } from "@/components/inventory-url-copy";
import styles from "@/components/connection-inventory.module.css";
import { inventoryUuid, inventoryWebhookUrl } from "@/lib/connection-inventory";
import { readConnectionInventory, readRecentSourceDeliveries } from "@/lib/read-connection-inventory";

export const metadata = { title: "Source details" };

export default async function SourcePage({ params }: { params: Promise<{ projectId: string; sourceId: string }> }) {
  const { projectId, sourceId } = await params;
  if (!inventoryUuid.test(sourceId)) notFound();
  const config = await readConnectionInventory(projectId);
  const base = "/dashboard/projects/" + projectId;
  if (!config) return <section className="workspace-card" role="alert">
    <h1>Source could not be loaded</h1><Link href={base + "/sources"}>Back to sources</Link>
  </section>;
  const source = config.sources.find(item => item.id.toLowerCase() === sourceId.toLowerCase());
  if (!source) notFound();
  const url = inventoryWebhookUrl(source, process.env.NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN ?? "");
  const recent = await readRecentSourceDeliveries(projectId, source.id, config.token);
  const canManage = ["owner", "admin", "developer"].includes(config.project.role ?? "");
  const eventQuery = new URLSearchParams({ origin: "incoming", source_id: source.id });
  return <div className="workspace-main">
    <header className="workspace-heading">
      <div><Link className="workspace-back" href={base + "/sources"}>← Sources</Link>
        <p className="kicker">Source details</p><h1>{source.name}</h1><p>{source.provider} · {source.is_active ? "Active" : "Inactive"}</p></div>
      {canManage && <Link className="workspace-button" href={base + "/incoming"}>Manage source and routing</Link>}
    </header>
    <section className={"workspace-card " + styles.url}>
      <h2>Incoming webhook URL</h2>
      {url ? <InventoryUrlCopy url={url} /> : <p>Incoming URL is unavailable for this source.</p>}
    </section>
    <section className="workspace-card">
      <h2>Recent deliveries</h2>
      <p>Delivery results from this source. A request may produce more than one delivery.</p>
      {!recent ? <p role="status">Delivery data is unavailable right now.</p> :
        !recent.results.length ? <p>No deliveries recorded for this source.</p> :
          <ul className={styles.list}>
            {recent.results.slice(0, 5).map(event => <li className={styles.row} key={event.id}>
              <Link href={base + "/events/" + event.id}>{event.event_type || "Delivery details"}</Link>
              <span>{event.status}</span>
              <span>{event.destination_name}</span>
              <time dateTime={event.created_at}>{new Date(event.created_at).toLocaleString("en-GB", { timeZone: "UTC" })} UTC</time>
            </li>)}
          </ul>}
      <Link href={base + "/events?" + eventQuery.toString()}>Open delivery logs for this source</Link>
    </section>
  </div>;
}
