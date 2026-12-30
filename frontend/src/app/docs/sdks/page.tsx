import type { Metadata } from "next";
import Link from "next/link";
import { DocsClientPage, ClientGuideSection } from "@/components/docs-client-page";
import { DocsCodeBlock as CodeBlock } from "@/components/docs-code-block";
import { languageSdkExamples, languageSdkSetup, sdkSourceRevision, sdkSourceCheckout, publishedLegacyGo } from "@/data/language-sdk-examples";
import { sdkVerificationExamples } from "@/data/sdk-verification-examples";
import { publicMetadata } from "@/lib/public-metadata";

export const metadata: Metadata = publicMetadata("Hookstride SDK documentation", "Installation, sending events, signature verification and compatibility for the Hookstride Python, JavaScript, TypeScript, Go, PHP, Java, Rust, Ruby and C++ SDKs.", "/docs/sdks");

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
    <DocsClientPage topic={topic} title="Hookstride SDKs" description="Connect your server-side applications to Hookstride in eight languages. Choose your SDK, install it, send events using API v2, and authenticate delivered webhooks.">
      <ClientGuideSection id="compatibility" title="Release & compatibility">
        <div className="info-card">
          <h3>Current SDK source and API versions</h3>
          <p>The documented SDK source uses API v2 by default on the canonical Hookstride production and development HTTPS origins. Other trusted HTTPS origins default to v1. All eight SDKs accept explicit v1 or v2 selection for compatible origins; they do not switch versions, follow redirects or automatically retry submissions.</p>
          <p>The SDK limits serialized UTF-8 JSON payloads to 256 KiB for v2 and 64 KiB for v1. Use the package or source installation shown below, not an unverified registry package. The previously published Go module {publishedLegacyGo.version} uses API v1 only and is not the SDK source documented in these examples.</p>
        </div>
        <div className="error-table-wrap">
          <table className="error-table">
            <thead><tr><th scope="col">Language</th><th scope="col">Runtime</th><th scope="col">Package or module</th><th scope="col">Installation</th></tr></thead>
            <tbody>{languageSdkExamples.map(({ id, name, runtime }) => (
              <tr key={id}><th scope="row"><a className="guide-link" href={`#sdk-${id}`}>{name}</a></th><td>{runtime}</td><td>{languageSdkSetup[id].coordinate}</td><td>{languageSdkSetup[id].distribution}</td></tr>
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
        <p>For source installation, clone the official repository and pin the exact documented revision. See each language below for its setup and package coordinates. The source instructions are for the current API v2-capable SDKs; public registry installation is listed only when the registry release is verified.</p>
        <CodeBlock id="sdk-doc-source-clone" copyLabel="Copy SDK source checkout">{sdkSourceCheckout}</CodeBlock>
        <p>For a browser, mobile or embedded device, call your own authenticated backend; do not embed a project API key inside distributed client applications. These server-side SDKs, including the C++ library, are not microcontroller libraries.</p>
      </ClientGuideSection>
      <ClientGuideSection id="sending" title="Send safely and interpret receipts">
        <p>Submit an event after your business transaction succeeds. Use a stable idempotency key derived from the logical event identity, not a new timestamp for every retry. A production-safe integration can persist a transactional outbox and drain it from a worker. Acknowledgement by Hookstride is not acknowledgement by your receiver.</p>
        <div className="info-card">
          <h3>200, 201, 202 and uncertain requests</h3>
          <p>HTTP 200 returns an idempotently accepted receipt; HTTP 201 is new funded acceptance. When the API permits negotiated credit holds, API v2 alone sends <code>X-Hookstride-Accept-Held-Events: 1</code> and accepts HTTP 202 only for <code>held_for_credits</code> with <code>credit_hold_expires_at</code>. A held receipt is not queued or delivered; retain its original ID and deadline. HTTP 429/503 are not successful receipts. Invalid or malformed v2 receipts are not treated as success.</p>
          <p>After uncertainty, use the same HTTPS origin, API version, idempotency key, destination, type and unchanged payload. A conflicting reuse is rejected. Do not retry with a new key or automatically fall back to another API version. Respect backpressure and reconcile the original receipt before issuing another distinct event.</p>
        </div>
        <p>Inspect a returned event ID in the Delivery Inspector before assuming delivery. A 202 is an accepted hold, not successful receiver delivery or a new funded event. Read <Link href="/docs#credit-metering" className="guide-link">credit metering and delivery continuity</Link> and the <Link href="/docs#errors" className="guide-link">error guide</Link>.</p>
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

      {languageSdkExamples.map(({ id, name, runtime, code, development }) => {
        const setup = languageSdkSetup[id];
        return (
          <ClientGuideSection key={id} id={`sdk-${id}`} title={`${name} SDK`}>
            <p className="font-mono text-xs text-zinc-400">{runtime} · {setup.distribution}</p>
            <h3 className="guide-subheading">Install</h3>
            <p className="font-mono text-xs text-zinc-400">{setup.coordinate}</p>
            <p>{setup.note}</p>
            {setup.commands.map(([label, command], i) => (
              <div key={label}>
                <h4 className="font-medium text-xs text-zinc-100">{label}</h4>
                <CodeBlock id={`sdk-doc-install-${id}-${i}`} copyLabel={`Copy ${name} ${label.toLowerCase()} command`}>{command}</CodeBlock>
              </div>
            ))}
            {id === "go" && <div className="info-card">
              <h4>Legacy published Go module (API v1 only)</h4>
              <p>Use only with an origin that still accepts API v1. The legacy version does not expose the current v2 receipt method or selector used below.</p>
              <CodeBlock id="sdk-doc-legacy-go" copyLabel="Copy legacy Go installation command">{publishedLegacyGo.install}</CodeBlock>
            </div>}
            <h3 className="guide-subheading">Send an event from your server</h3>
            <CodeBlock id={`sdk-doc-send-${id}`} copyLabel={`Copy ${name} send example`}>{code}</CodeBlock>
            <p>The examples use the documented source client. Set the project delivery key and destination UUID in your server process. The Go, Java and Rust snippets belong inside your application function or method; Rust uses an async function returning a Result. Reuse the exact idempotency key for the same logical event.</p>
            <h3 className="guide-subheading">Use the development environment or select an API version</h3>
            <p>Canonical production uses <code>https://api.hookstride.com</code>. Development uses <code>https://api-dev.hookstride.com</code> with credentials and destinations from that environment. The SDK appends its versioned event path. The following sets API v2 explicitly; choose v1 only for a compatible origin.</p>
            <CodeBlock id={`sdk-doc-environment-${id}`} copyLabel={`Copy ${name} development configuration`}>{development}</CodeBlock>
            <h3 className="guide-subheading">Verify a signed delivery</h3>
            <CodeBlock id={`sdk-doc-verify-${id}`} copyLabel={`Copy ${name} verification example`}>{sdkVerificationExamples[id]}</CodeBlock>
            <p>Reject unverifiable requests before processing. Deduplicate using the verified signed ID; persist and acknowledge safely. The verification result alone does not prove processing succeeded.</p>
            <h3 className="guide-subheading">Run local tests</h3>
            <CodeBlock id={`sdk-doc-test-${id}`} copyLabel={`Copy ${name} local test command`}>{offlineTests[id]}</CodeBlock>
            <p className="text-xs">Run from the SDK repository root unless the command changes directory. Tests exercise synthetic requests and signature fixtures, not production deliveries. <a href={`https://github.com/quarj0/hookstride-sdks/tree/${sdkSourceRevision}/sdk/${id}`} className="guide-link">Source and release-specific README →</a>{id === "go" && <> · <a href="https://github.com/quarj0/hookstride-sdks/releases/tag/sdk%2Fgo%2Fv0.1.0" className="guide-link">Go release notes →</a></>}</p>
          </ClientGuideSection>
        );
      })}

      <ClientGuideSection id="troubleshooting" title="Troubleshooting and migration">
        <div className="error-table-wrap"><table className="error-table"><thead><tr><th scope="col">Symptom</th><th scope="col">What to check</th></tr></thead><tbody>
          <tr><td>Package not found</td><td>Use the exact source installation recipe above. Do not assume a matching public registry package exists until its release is verified.</td></tr>
          <tr><td>401 / 403</td><td>Check credential type, project ownership, endpoint key scope and environment.</td></tr>
          <tr><td>404 after a version change</td><td>Check the origin and explicit API version. The current source uses v2 on canonical origins; the legacy Go v0.1.0 tag uses v1 only. Use a verified compatible client or the HTTP API.</td></tr>
          <tr><td>409 conflict</td><td>The same idempotency key was reused with different event data. Recover the original submission or create a new key only for a new logical event.</td></tr>
          <tr><td>429 or 503</td><td>Respect the server’s retry advice, back off and preserve your original idempotency key. If the SDK does not expose Retry-After, consult your transport or use the HTTP API. Check the original receipt before trying again.</td></tr>
          <tr><td>Receiver rejects signature</td><td>Check the untouched body, single headers, destination signing secret and timestamp freshness. Confirm the delivery format matches the helper.</td></tr>
        </tbody></table></div>
        <p>For the HTTP API, follow the <Link href="/docs#quickstart" className="guide-link">HTTP quickstart</Link> and <Link href="/docs/reference" className="guide-link">API reference</Link>. For support, share the event ID, HTTP status, timestamps and SDK release, but keep credentials and customer payloads private. <Link href="/support" className="guide-link">Contact support →</Link></p>
      </ClientGuideSection>
    </DocsClientPage>
  );
}
