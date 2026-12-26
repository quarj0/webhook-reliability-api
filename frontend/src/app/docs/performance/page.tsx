import type { Metadata } from "next";
import Link from "next/link";
import { PublicShell } from "@/components/public-shell";
import { DocsBenchmarkChart } from "@/components/docs-benchmark-chart";
import { publicMetadata } from "@/lib/public-metadata";
import styles from "./performance.module.css";

export const metadata: Metadata = publicMetadata(
  "Webhook intake performance",
  "An isolated Hookstride benchmark measuring durable webhook intake, with per-project latency, experimental setup and limitations.",
  "/docs/performance",
);

const benchmarkRevision = "910bb934c2b41364dbe20e6ad5bdf5b3207ec4a0";

const results = [
  [800, "13.49", "74.31", "171.20"],
  [800, "13.06", "74.24", "183.56"],
  [800, "13.07", "76.02", "234.53"],
  [800, "13.24", "71.08", "113.36"],
  [800, "13.28", "76.76", "134.62"],
  [80, "12.19", "41.31", "118.91"],
  [80, "11.97", "66.28", "107.12"],
] as const;

export default function PerformancePage() {
  return (
    <PublicShell>
      <main id="main" className={styles.report}>
        <header className={styles.intro}>
          <Link href="/docs" className={styles.back}>Developer documentation</Link>
          <h1>Webhook intake benchmark</h1>
          <p>
            Hookstride accepted and reconciled all <strong>4,160</strong> synthetic requests at a
            scheduled rate of <strong>520 requests per second</strong> for eight seconds.
            This was a short, isolated CI test over loopback using a candidate intake
            configuration. It was not a production measurement.
          </p>
          <dl className={styles.details}>
            <div><dt>Run date</dt><dd><time dateTime="2026-12-06">December 6, 2026</time></dd></div>
            <div><dt>Tested revision</dt><dd><code>{benchmarkRevision}</code></dd></div>
          </dl>
        </header>

        <section aria-labelledby="results-heading" className={styles.section}>
          <h2 id="results-heading">Results</h2>
          <p>
            Latency is measured from each request’s scheduled send time to receipt of
            the full HTTP response, including any wait in the load generator.
            Percentiles are calculated per project, not pooled.
          </p>
          <DocsBenchmarkChart results={results} />
          <table className={styles.table}>
            <caption>Accepted requests and latency by project (milliseconds)</caption>
            <thead>
              <tr>
                <th scope="col">Project</th>
                <th scope="col">Accepted / sent</th>
                <th scope="col">p50</th>
                <th scope="col">p95</th>
                <th scope="col">p99</th>
              </tr>
            </thead>
            <tbody>
              {results.map(([accepted, p50, p95, p99], index) => (
                <tr key={index}>
                  <th scope="row">{index + 1}</th>
                  <td>{accepted} / {accepted}</td>
                  <td>{p50}</td>
                  <td>{p95}</td>
                  <td>{p99}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p>
            There were no throttled requests, HTTP 503 responses, generator drops or
            unexpected errors. Every acknowledged event ID matched its database receipt,
            and event, usage, outbox and receipt totals agreed for every project.
          </p>
          <p>
            In two earlier runs that day, the same test accepted every request on
            different application revisions. Per-project p99 was higher:
            379–483 ms in one run and 619–823 ms in the other. The latest result is a
            snapshot, not a tail-latency promise.
          </p>
        </section>

        <section aria-labelledby="method-heading" className={styles.section}>
          <h2 id="method-heading">Method</h2>
          <ol>
            <li>
              Run the Go 1.27.4 HTTP test server and generator inside the same
              network-isolated Linux x86-64 container as a fresh PostgreSQL 17
              Alpine fixture, using 12 database writer and 4 reader connections.
            </li>
            <li>
              Use seven projects and one fixture destination per project. Submit
              small JSON events with unique idempotency keys to <code>/api/v2/events/</code>.
              Schedule five projects at 100 requests per second each and two at
              10 each. Use 128 generator workers and a bounded 1,024-entry queue;
              count any dropped offer as a miss.
            </li>
            <li>
              Keep the eight-second schedule independent of response times.
              Count first-pass HTTP 201 responses and reconcile their identities
              and durable records in PostgreSQL. Compute p50, p95 and p99 using
              the nearest rank among accepted requests within each project.
            </li>
          </ol>
          <p>
            This measures durable acknowledgment and queuing. It does not include
            webhook delivery to a destination, public networking, TLS or the edge
            proxy. The fixture’s admission settings differ from deployed
            configuration. This test does not establish sustained capacity or
            a service-level agreement.
          </p>
        </section>
      </main>
    </PublicShell>
  );
}
