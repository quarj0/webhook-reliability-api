import Link from "next/link";
import { useCases, guidePath } from "@/lib/acquisition";
import { unifiedComparisonMatrix } from "@/lib/competitor-comparisons";
import "./acquisition.css";

export function AcquisitionHome() {
  return (
    <>
      <section className="section" id="observability">
        <div className="container">
          <div className="section-intro">
            <span className="eyebrow">DELIVERY VISIBILITY</span>
            <h2>See what happened to every retained event.</h2>
            <p>
              Inspect delivery attempts, diagnose failures, and choose between
              automatic recovery where enabled and manual replay.
            </p>
          </div>
          <div className="intro-cards">
            <article>
              <h3>History and recovery</h3>
              <p>
                View event and attempt history, export supported records, and
                recover eligible retained events after fixing the receiver.
              </p>
              <Link className="text-link" href="/docs">
                Explore delivery and replay documentation →
              </Link>
            </article>
            <article>
              <h3>Developer tooling</h3>
              <p>
                Inspect queue metrics and delivery health. Use the CLI for
                structured JSON output and forward webhooks locally during
                development.
              </p>
              <Link className="text-link" href="/docs">
                Explore developer tooling →
              </Link>
            </article>
          </div>
        </div>
      </section>

      <section className="section" id="security">
        <div className="container">
          <div className="section-intro">
            <span className="eyebrow">SECURITY</span>
            <h2>Signed delivery, scoped access.</h2>
            <p>
              HMAC-SHA256 signing, destination secret rotation, destination URL
              validation and redirect prevention, project-scoped authorization,
              hashed API keys with expiry and revocation, MFA, rate limits and
              payload limits.
            </p>
            <Link className="text-link" href="/security">
              Read the technical security model →
            </Link>
          </div>
        </div>
      </section>

      <section className="section product-intro" id="compare">
        <div className="container">
          <div className="section-intro">
            <span className="eyebrow">COMPARE</span>
            <h2>How Hookstride compares.</h2>
            <p>
              Evaluate bidirectional webhook routing, automatic recovery,
              polling streams where provisioned, and prepaid pricing against Svix, Hookdeck, and
              Hook0.
            </p>
          </div>
          <div className="acq-table-wrap" role="region" aria-label="Webhook platform comparison" tabIndex={0}>
            <table className="acq-table">
              <thead>
                <tr>
                  <th scope="col">Capability</th>
                  <th scope="col">Hookstride</th>
                  <th scope="col"><Link href="/compare/svix">Svix</Link></th>
                  <th scope="col"><Link href="/compare/hookdeck">Hookdeck</Link></th>
                  <th scope="col"><Link href="/compare/hook0">Hook0</Link></th>
                </tr>
              </thead>
              <tbody>
                {unifiedComparisonMatrix.map((row) => (
                  <tr key={row.capability}>
                    <th scope="row">{row.capability}</th>
                    <td>{row.hookstride}</td>
                    <td>{row.svix}</td>
                    <td>{row.hookdeck}</td>
                    <td>{row.hook0}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="intro-more" id="build-vs-buy">
            <Link className="text-link" href="/compare">Read detailed comparisons →</Link>{" · "}
            Building in-house instead?{" "}
            <Link className="text-link" href="/compare/build-vs-buy">
              Compare build vs. buy →
            </Link>
          </p>
        </div>
      </section>

      <section className="section" id="developer-resources">
        <div className="container">
          <div className="section-intro">
            <span className="eyebrow">DEVELOPER RESOURCES</span>
            <h2>Start with a real integration.</h2>
          </div>
          <div className="intro-cards">
            {useCases.map((item) => (
              <article key={item.slug}>
                <h3>{item.title}</h3>
                <p>{item.description}</p>
                <Link className="text-link" href={"/use-cases/" + item.slug}>
                  Read the use case →
                </Link>
              </article>
            ))}
          </div>
          <p className="intro-more">
            <Link className="text-link" href="/tools">
              Explore free developer tools →
            </Link>
            {" · "}
            <Link className="text-link" href={guidePath}>
              Guide: at-least-once delivery and idempotency →
            </Link>
          </p>
        </div>
      </section>
    </>
  );
}
