import Link from "next/link";
import { comparisons, useCases, guidePath } from "@/lib/acquisition";
import "./acquisition.css";

export function AcquisitionHome() {
 return <>
  <section className="section" id="observability"><div className="container"><div className="section-intro"><span className="eyebrow">DELIVERY VISIBILITY</span><h2>See what happened to every retained event.</h2><p>Inspect delivery attempts, diagnose failures and decide when to replay.</p></div><div className="intro-cards"><article><h3>History and recovery</h3><p>View event and attempt history, export supported records, and replay eligible retained events after fixing the receiver.</p><Link className="text-link" href="/docs">Explore delivery and replay documentation →</Link></article><article><h3>Developer tooling</h3><p>Inspect queue metrics and delivery health. Use the CLI for structured JSON output and previews of supported changes before confirmation. Use local webhook forwarding to test your receiving application during development.</p><Link className="text-link" href="/docs">Explore developer tooling →</Link></article></div></div></section>
  <section className="section" id="security"><div className="container"><div className="section-intro"><span className="eyebrow">SECURITY</span><h2>Signed delivery, scoped access.</h2><p>HMAC-SHA256 signing, destination secret rotation, destination URL validation and redirect prevention, project-scoped authorization, hashed API keys with expiry and revocation, MFA, rate limits and payload limits.</p><Link className="text-link" href="/security">Read the technical security model →</Link></div></div></section>
  <section className="section product-intro" id="build-vs-buy"><div className="container"><div className="section-intro"><span className="eyebrow">BUILD OR BUY</span><h2>Sending HTTP is easy. Operating delivery is harder.</h2><p>Reliable webhook infrastructure needs persistent events, backoff and Retry-After handling, recovery of stalled deliveries, signing, replay and attempt logs. Keep control of your business logic without maintaining that transport layer yourself.</p><Link className="text-link" href="/compare/build-vs-buy">Compare building your own webhook system →</Link></div><section className="acq-competitor-comparison" id="webhook-platform-comparisons" aria-labelledby="webhook-platform-comparisons-heading">
    <div className="acq-competitor-intro">
      <span className="eyebrow">PLATFORM COMPARISONS</span>
      <h2 id="webhook-platform-comparisons-heading">Compare Hookstride with other webhook platforms.</h2>
      <p>Explore how Hookstride compares in delivery reliability, routing, developer tooling and pricing.</p>
    </div>
    <div className="intro-cards">{comparisons.slice(1).map(item=><article key={item.slug}><h3>{item.title}</h3><p>{item.description}</p><Link className="text-link" href={"/compare/"+item.slug}>Read the comparison →</Link></article>)}</div>
  </section></div></section>
  <section className="section" id="developer-resources"><div className="container"><div className="section-intro"><span className="eyebrow">DEVELOPER RESOURCES</span><h2>Start with a real integration.</h2></div><div className="intro-cards">{useCases.map(item=><article key={item.slug}><h3>{item.title}</h3><p>{item.description}</p><Link className="text-link" href={"/use-cases/"+item.slug}>Read the use case →</Link></article>)}</div><p className="intro-more"><Link className="text-link" href="/tools">Explore free developer tools →</Link>{" · "}<Link className="text-link" href={guidePath}>Guide: at-least-once delivery and idempotency →</Link></p></div></section>
 </>;
}
