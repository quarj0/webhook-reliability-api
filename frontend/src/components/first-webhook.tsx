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
            <li><Link href={root + "/settings?tab=keys"}>Open your project API keys</Link> and keep it in your backend.</li>
            <li>If destination setup offers a signed test, use it with your test receiver. Otherwise, follow the <Link href="/docs#quickstart">send-event quickstart</Link> with a small test payload and your destination ID.</li>
          </ol>
          <p><Link href={root + "/events"}>Check delivery logs</Link>. An accepted event is queued, not delivered. If it’s still pending, check the attempt history and next retry. If it failed, check the receiver’s status and response.</p>
        </details>

        <details name="first-webhook-path">
          <summary>Receive a webhook</summary>
          <ol>
            <li><Link href={root + "/connections/new"}>Create an incoming connection</Link>. Choose an available sender and an HTTPS destination in this project.</li>
            <li>Confirm routing, then register the issued URL with your sender and trigger a signed test if supported.</li>
          </ol>
          <p><Link href={root + "/events?origin=incoming"}>Check incoming delivery logs</Link>. If no event appears, check that the sender used the source URL and signing secret, and that the event matched a route or a default destination.</p>
        </details>
      </div>
      <p className="workspace-muted">Filters, transformations and additional destinations can wait until a test is delivered.</p>
    </section>
  );
}
