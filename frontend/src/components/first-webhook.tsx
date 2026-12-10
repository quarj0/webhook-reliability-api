import Link from "next/link";
import styles from "./first-webhook.module.css";

export function FirstWebhook({ projectId }: { projectId: string }) {
  const root = "/dashboard/projects/" + projectId;

  return (
    <section className={"workspace-card " + styles.guide} id="first-webhook" aria-labelledby="first-webhook-title">
      <h2 id="first-webhook-title">Set up your first webhook</h2>
      <p>Choose what this project should do. You’ll stay in your current workspace.</p>

      <div className={styles.choices}>
        <details name="first-webhook-path">
          <summary>Send a webhook</summary>
          <ol>
            <li><Link href={root + "/destinations#first-destination"}>Add a destination</Link> with an HTTPS receiver you control.</li>
            <li><Link href={root + "#keys"}>Create a project API key</Link> and keep it in your backend.</li>
            <li>If destination setup offers a signed test, use it with your test receiver. Otherwise, follow the <Link href="/docs#quickstart">send-event quickstart</Link> with a small test payload and your destination ID.</li>
          </ol>
          <p><Link href={root + "/events"}>Check delivery logs</Link>. An accepted event is queued, not delivered. If it’s still pending, check the attempt history and next retry. If it failed, check the receiver’s status and response.</p>
        </details>

        <details name="first-webhook-path">
          <summary>Receive a webhook</summary>
          <ol>
            <li><Link href={root + "/destinations#first-destination"}>Add a destination</Link> for verified events.</li>
            <li><Link href={root + "/incoming#incoming-source"}>Create an incoming source</Link>. Choose a provider available to your project and configure its signing secret.</li>
            <li>Set a destination or a matching route in Connections, then give the source URL to your provider and send a test from the provider if it supports one.</li>
          </ol>
          <p><Link href={root + "/events?origin=incoming"}>Check incoming delivery logs</Link>. If no event appears, check that the sender used the source URL and signing secret, and that the event matched a route or a default destination.</p>
        </details>
      </div>
      <p className="workspace-muted">Filters, transformations and additional destinations can wait until a test is delivered.</p>
    </section>
  );
}
