import type { Metadata } from "next";
import Link from "next/link";
import { DocsClientPage, ClientGuideSection } from "@/components/docs-client-page";
import { DocsCodeBlock as CodeBlock } from "@/components/docs-code-block";
import { languageSdkExamples, languageSdkSetup } from "@/data/language-sdk-examples";
import { sdkVerificationExamples } from "@/data/sdk-verification-examples";
import { publicMetadata } from "@/lib/public-metadata";

export const metadata: Metadata = publicMetadata("Hookstride SDK documentation", "Installation, sending events, signature verification and compatibility for the Hookstride Python, JavaScript, TypeScript, Go, PHP, Java, Rust, Ruby and C++ SDKs.", "/docs/sdks");

const sdkRevision = "f469bf011418baf9665dbe0c3ae3a23089ad5999";
const topic = {
  title: "Language SDKs",
  path: "/docs/sdks",
  sections: [
    ["compatibility", "Release & compatibility"],
    ["setup", "Credentials & setup"],
    ["sending", "Send safely"],
    ["receiving", "Verify deliveries"],
    ...languageSdkExamples.map(({ id, name }) => [`sdk-${id}`, name] as const),
    ["troubleshooting", "Troubleshooting & migration"],
  ] as const,
};

const offlineTests: Record<typeof languageSdkExamples[number]["id"], string> = {
  python: "python -m unittest discover -s sdk/python/tests -v",
  node: "cd sdk/node\nnpm test",
  go: "cd sdk/go\ngo test ./...",
  php: "cd sdk/php\ncomposer test",
  java: "mvn -f sdk/java/pom.xml verify",
  rust: "cargo test --manifest-path sdk/rust/Cargo.toml",
  ruby: "cd sdk/ruby\nruby test/contract.rb",
  cpp: "ctest --test-dir build/hookstride-cpp --output-on-failure",
};

export default function SdkDocsPage() {
  return (
    <DocsClientPage topic={topic} title="Hookstride SDKs" description="Connect your server-side applications to Hookstride in eight languages. Install the SDK, submit events with a stable idempotency key, and authenticate the webhooks delivered to your receiver.">
      <ClientGuideSection id="compatibility" title="Release & compatibility">
        <div className="info-card">
          <h3>Current distribution</h3>
          <p>The public SDK source revision documented here and the released Go module v0.1.0 use legacy v1 intake. The v2 transport and registry release candidates are awaiting review and publication. They are not yet installable as stable v2 SDK packages.</p>
          <p>Use an existing release only with an environment that still accepts its API version. For a v2-only environment, integrate using the <Link href="/docs/reference#endpoint-post-api-v2-events" className="guide-link">v2 event API</Link> instead until the new SDKs are released. Changing a base origin does not change a client's compiled API path.</p>
        </div>
        <div className="error-table-wrap">
          <table className="error-table">
            <thead><tr><th scope="col">Language</th><th scope="col">Minimum runtime</th><th scope="col">Installation</th></tr></thead>
            <tbody>{languageSdkExamples.map(({ id, name, runtime }) => (
              <tr key={id}><th scope="row"><a className="guide-link" href={`#sdk-${id}`}>{name}</a></th><td>{runtime}</td><td>{id === "go" ? "Published module v0.1.0" : "Build or install from source"}</td></tr>
            ))}</tbody>
          </table>
        </div>
        <p>Check the <a href="https://github.com/quarj0/hookstride-sdks" className="guide-link">official SDK repository</a> for source, current releases, and individual runtime requirements. The <Link href="/docs/cli" className="guide-link">CLI</Link> is a separate command-line application.</p>
      </ClientGuideSection>
      <ClientGuideSection id="setup" title="Get your credentials and install">
        <div className="guide-grid">
          <article className="info-card"><h3>1. Create a destination</h3><p>Use a public HTTPS receiver you control. Copy the destination UUID from the same project where you create your key.</p></article>
          <article className="info-card"><h3>2. Generate a delivery API key</h3><p>Store your project delivery key as <code>HOOKSTRIDE_API_KEY</code> on your sending server and the UUID as <code>HOOKSTRIDE_DESTINATION_ID</code>. Never put credentials in frontend code.</p></article>
          <article className="info-card"><h3>3. Secure the receiver</h3><p>Store the destination-specific signing secret as <code>HOOKSTRIDE_SIGNING_SECRET</code> on your receiving service. It is not the API key.</p></article>
        </div>
        <p>For source-installed SDKs, clone the official repository and pin the documented revision. Review the source and choose the appropriate SDK for your runtime. Go users can install the tagged module directly instead.</p>
        <CodeBlock id="sdk-doc-source-clone" copyLabel="Copy SDK source checkout">{`git clone https://github.com/quarj0/hookstride-sdks.git\ncd hookstride-sdks\ngit checkout ${sdkRevision}`}</CodeBlock>
        <p>For a browser, mobile or embedded device, call your own authenticated backend; do not embed a project API key inside distributed client applications. These server-side SDKs, including the C++ library, are not microcontroller libraries.</p>
      </ClientGuideSection>
      <ClientGuideSection id="sending" title="Send safely and interpret receipts">
        <p>Submit an event after your business transaction succeeds. Use a stable idempotency key derived from the logical event identity, not a new timestamp for every retry. A production-safe integration can persist a transactional outbox and drain it from a worker. Acknowledgement by Hookstride is not acknowledgement by your receiver.</p>
        <div className="info-card">
          <h3>200, 201 and uncertain requests</h3>
          <p>The currently documented SDK versions expect HTTP 200 for an existing idempotent event or 201 for new acceptance. They do not promise support for negotiated v2 held receipts. If a send is uncertain, retry the same key and exact event data only; a conflicting reuse is rejected. Handle transport errors and backpressure explicitly instead of issuing duplicate events.</p>
        </div>
        <p>Inspect a returned event ID in the Delivery Inspector before assuming delivery. For v2 credit exhaustion, 202 held receipts are opt-in and must be handled as a separate state. Read <Link href="/docs#credit-metering" className="guide-link">credit metering and delivery continuity</Link> and the <Link href="/docs#errors" className="guide-link">error guide</Link>.</p>
      </ClientGuideSection>
      <ClientGuideSection id="receiving" title="Verify incoming delivery signatures">
        <p>Authenticate at your receiver before parsing JSON. Pass the exact raw bytes and the single original values of <code>X-Webhook-Timestamp</code>, <code>X-Webhook-Signature</code> and, for the default envelope, <code>X-Webhook-Id</code>. Reject missing, duplicate or invalid headers. Use the destination’s signing secret and a synchronized clock (five-minute default tolerance). These verification helpers implement Hookstride’s documented legacy HMAC envelope; they are not generic Standard Webhooks provider verifiers.</p>
        <ol className="list-decimal space-y-2 pl-5">
          <li>Read and bound the body without modifying it.</li>
          <li>Verify the signature and timestamp; for a standard delivery envelope also match the supplied header ID against the signed body.</li>
          <li>Persist the authenticated event ID under a uniqueness constraint before returning 2xx, and perform side effects idempotently with a durable worker.</li>
          <li>For raw or mapped payloads, use the raw-signature helper and validate your own body schema. Include an authenticated identifier in a field map if deduplication depends on it. Unsigned headers alone cannot prove identity.</li>
        </ol>
        <p>See the <Link href="/docs#receive-webhooks" className="guide-link">framework receiver examples</Link> for the HTTP adapter and durable receipt patterns. The snippets below focus on the SDK calls and assume you have already captured and validated your HTTP framework inputs.</p>
      </ClientGuideSection>

      {languageSdkExamples.map(({ id, name, runtime, code }) => {
        const setup = languageSdkSetup[id];
        return (
          <ClientGuideSection key={id} id={`sdk-${id}`} title={`${name} SDK`}>
            <p className="font-mono text-xs text-zinc-400">{runtime} · {id === "go" ? "Published v0.1.0 (legacy transport)" : "Source distribution (legacy transport)"}</p>
            <h3 className="guide-subheading">Install</h3>
            <p>{setup.note}</p>
            {setup.commands.map(([label, command], i) => (
              <div key={label}>
                <h4 className="font-medium text-xs text-zinc-100">{label}</h4>
                <CodeBlock id={`sdk-doc-install-${id}-${i}`} copyLabel={`Copy ${name} ${label.toLowerCase()} command`}>{command}</CodeBlock>
              </div>
            ))}
            <h3 className="guide-subheading">Send an event from your server</h3>
            <CodeBlock id={`sdk-doc-send-${id}`} copyLabel={`Copy ${name} send example`}>{code}</CodeBlock>
            <p>Use an environment-compatible client release. Replace placeholder destination IDs and inject the project key in your server process. The Go, Java and Rust snippets belong inside your application function or method; Rust uses an async function returning a Result. Reuse the exact key for a retry of the same logical event.</p>
            <h3 className="guide-subheading">Verify a signed delivery</h3>
            <CodeBlock id={`sdk-doc-verify-${id}`} copyLabel={`Copy ${name} verification example`}>{sdkVerificationExamples[id]}</CodeBlock>
            <p>Reject unverifiable requests before processing. Deduplicate using the verified signed ID; persist and acknowledge safely. The verification result alone does not prove processing succeeded.</p>
            <h3 className="guide-subheading">Run local tests</h3>
            <CodeBlock id={`sdk-doc-test-${id}`} copyLabel={`Copy ${name} local test command`}>{offlineTests[id]}</CodeBlock>
            <p className="text-xs">Run from the SDK repository root unless the command changes directory. Tests exercise synthetic requests and signature fixtures, not production deliveries. <a href={`https://github.com/quarj0/hookstride-sdks/tree/${sdkRevision}/sdk/${id}`} className="guide-link">Source and release-specific README →</a>{id === "go" && <> · <a href="https://github.com/quarj0/hookstride-sdks/releases/tag/sdk%2Fgo%2Fv0.1.0" className="guide-link">Go release notes →</a></>}</p>
          </ClientGuideSection>
        );
      })}

      <ClientGuideSection id="troubleshooting" title="Troubleshooting and migration">
        <div className="error-table-wrap"><table className="error-table"><thead><tr><th scope="col">Symptom</th><th scope="col">What to check</th></tr></thead><tbody>
          <tr><td>Package not found</td><td>Use the source recipe for packages not yet published to a registry; the published Go module uses its tagged import.</td></tr>
          <tr><td>401 / 403</td><td>Check credential type, project ownership, endpoint key scope and environment.</td></tr>
          <tr><td>404 after a version change</td><td>Legacy SDKs use v1. For v2-only deployments, use the canonical HTTP API until the v2 SDK release is available.</td></tr>
          <tr><td>409 conflict</td><td>The same idempotency key was reused with different event data. Recover the original submission or create a new key only for a new logical event.</td></tr>
          <tr><td>429 or 503</td><td>Respect the server’s retry advice, back off and preserve your original idempotency key. If the SDK does not expose Retry-After, consult your transport or use the HTTP API for negotiated v2 behavior.</td></tr>
          <tr><td>Receiver rejects signature</td><td>Check the untouched body, single headers, destination signing secret and timestamp freshness. Confirm the delivery format matches the helper.</td></tr>
        </tbody></table></div>
        <p>For v2 now, follow the <Link href="/docs#quickstart" className="guide-link">HTTP quickstart</Link> and <Link href="/docs/reference" className="guide-link">API reference</Link>. For support, share the event ID, HTTP status, timestamps and SDK release, but keep credentials and customer payloads private. <Link href="/support" className="guide-link">Contact support →</Link></p>
      </ClientGuideSection>
    </DocsClientPage>
  );
}
