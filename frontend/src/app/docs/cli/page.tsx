import type { Metadata } from "next";
import Link from "next/link";
import { DocsClientPage, ClientGuideSection } from "@/components/docs-client-page";
import { DocsCodeBlock as CodeBlock } from "@/components/docs-code-block";
import { publicMetadata } from "@/lib/public-metadata";

export const metadata: Metadata = publicMetadata("Hookstride CLI documentation", "Install the Hookstride CLI, authenticate securely, manage projects and destinations, inspect deliveries and learn command options and troubleshooting.", "/docs/cli");

const topic = {
  title: "CLI & console",
  path: "/docs/cli",
  sections: [
    ["compatibility", "Release & compatibility"], ["install", "Installation"], ["authentication", "Authentication"], ["environments", "Environments & project context"],
    ["console", "Interactive console"], ["management", "Projects & destinations"], ["send", "Send & inspect events"], ["observability", "Metrics & exports"],
    ["incoming", "Incoming sources"], ["actions", "Confirmed actions"], ["automation", "Scripting & account information"], ["v2-development", "API v2 in development"], ["troubleshooting", "Troubleshooting"],
  ] as const,
};

export default function CliDocsPage() {
  return (
    <DocsClientPage topic={topic} title="Hookstride CLI & interactive console" description="Manage webhook infrastructure from your terminal. Inspect deliveries, provision resources, send test events and automate supported tasks with the same account and project boundaries as the dashboard.">
      <ClientGuideSection id="compatibility" title="Release & compatibility">
        <div className="info-card">
          <h3>CLI 1.2.0 · Published on PyPI · API v1 &amp; v2</h3>
          <p>CLI 1.2.0 supports API v1 and v2 for delivery and management. Production defaults to API v1; development defaults to API v2. Install it using the commands below. The <a className="guide-link" href="https://pypi.org/project/hookstride-cli/">official PyPI release history</a> records published versions.</p>
          <p>Use <code>--api-version v1</code> or <code>--api-version v2</code> with an origin that supports the selected version. The CLI never switches API versions after an error. See <a className="guide-link" href="#v2-development">API v2 in development</a>.</p>
        </div>
        <p>Run <code>hookstride --version</code> to check your installed release.</p>
      </ClientGuideSection>
      <ClientGuideSection id="install" title="Installation">
        <p>Python 3.11 or newer is required. Install the published 1.2.0 release with uv or pipx rather than adding it to your service’s runtime dependencies. The install commands select the latest published release. For a reproducible build, optionally pin <code>hookstride-cli==1.2.0</code>.</p>
        <h3 className="guide-subheading">Install with uv</h3>
        <CodeBlock id="cli-uv-install" copyLabel="Copy uv installation">{"uv tool install hookstride-cli\nhookstride --version\nhookstride status"}</CodeBlock>
        <h3 className="guide-subheading">Alternative: pipx</h3>
        <CodeBlock id="cli-pipx-install" copyLabel="Copy pipx installation">{"pipx install hookstride-cli\nhookstride --version"}</CodeBlock>
        <h3 className="guide-subheading">Manage an installed release</h3>
        <CodeBlock id="cli-upgrade" copyLabel="Copy uv upgrade command">{"uv tool upgrade hookstride-cli"}</CodeBlock>
        <p>For a pipx installation, use <code>pipx upgrade hookstride-cli</code>. To remove it, use <code>uv tool uninstall hookstride-cli</code> or <code>pipx uninstall hookstride-cli</code>. If you use pip in a Python virtual environment, run <code>pip install -U hookstride-cli</code>. Review release notes before upgrading production automation.</p>
      </ClientGuideSection>
      <ClientGuideSection id="authentication" title="Authentication and credentials">
        <div className="guide-grid">
          <article className="info-card"><h3>Control API token</h3><p><code>whrctl_...</code> authorizes account and project management within your verified role. Generate it in the dashboard and keep it in a secret store. A token does not grant permissions outside your role.</p></article>
          <article className="info-card"><h3>Project delivery API key</h3><p><code>whrk_...</code> sends events for its issuing project. A key with read permission is needed if you poll delivery status. It cannot replace a Control API token for management.</p></article>
          <article className="info-card"><h3>Destination signing secret</h3><p>Keep this secret exclusively on the receiver. It verifies delivery signatures and is not a CLI login credential.</p></article>
        </div>
        <p>For one-shot commands, inject a Control token into the shell without exposing it in the command history. This prompt works in Bash; interactive console login also accepts it at a hidden prompt.</p>
        <CodeBlock id="cli-auth-bash" copyLabel="Copy secure Control token prompt">{'read -rs -p "Control API token: " HOOKSTRIDE_CONTROL_TOKEN\necho\nexport HOOKSTRIDE_CONTROL_TOKEN\nhookstride auth status\nhookstride projects list'}</CodeBlock>
        <p>On completion run <code>unset HOOKSTRIDE_CONTROL_TOKEN</code>. Never pass real credentials in arguments or paste them into logs or support messages. See <Link href="/docs#authentication" className="guide-link">Authentication &amp; API key scopes</Link>.</p>
      </ClientGuideSection>
      <ClientGuideSection id="environments" title="Environments and project context">
        <p>The CLI defaults to the production origin and API v1. <code>--env dev</code> selects the development origin and API v2. Override the selected version using <code>--api-version</code> with a compatible origin. A development account is not the same as the Testing project within a workspace.</p>
        <CodeBlock id="cli-env-and-project" copyLabel="Copy environment and project commands">{"hookstride --env production projects list\nhookstride --env production projects use PROJECT_UUID\nhookstride --env production --project PROJECT_UUID events list\nhookstride --env dev --api-version v2 status"}</CodeBlock>
        <p>The selected project is saved separately for each environment, not the authentication tokens. An explicit <code>--project</code> UUID overrides the saved selection for one command. Use <code>config show</code> to review the current settings. Place global flags before subcommands. If using <code>--api-url</code>, use only a trusted HTTPS origin; it changes the origin, not the selected API version. The console retains the version selected at startup for that environment and uses the other environment’s default when you switch with <code>set env</code>.</p>
      </ClientGuideSection>
      <ClientGuideSection id="console" title="Interactive console">
        <CodeBlock id="cli-console-open" copyLabel="Copy console command">{"hookstride --env production console"}</CodeBlock>
        <p>Inside the console, enter the following commands. Replace <code>1</code> with a project number from the list, or use its UUID.</p>
        <CodeBlock id="cli-console-session" copyLabel="Copy console session examples">{"auth login\nshow projects\nuse 1\nshow destinations\nshow events\nhelp\nauth logout\nexit"}</CodeBlock>
        <p>Tab completes supported commands. <code>auth login</code> prompts privately; the console session holds the token in memory and <code>auth logout</code> clears it. Exit with <code>exit</code> or Ctrl+D. Standalone terminal commands need their own environment credential. Only switch API environments when the installed client supports that API version and you have a matching token.</p>
      </ClientGuideSection>
      <ClientGuideSection id="management" title="Projects and destinations">
        <p>These commands require the selected workspace role. Project creation requires the workspace account UUID shown by <code>hookstride --json projects list</code> or <code>actions workspaces</code>. Destination changes require developer access or higher. Use a destination you control.</p>
        <CodeBlock id="cli-management" copyLabel="Copy project and destination commands">{'hookstride projects list\nhookstride projects create --account ACCOUNT_UUID --name "Order notifications"\nhookstride projects use PROJECT_UUID\nhookstride projects update PROJECT_UUID --name "Order notifications EU"\nhookstride destinations list\nhookstride destinations create --name "Receiver" --url https://example.com/webhooks\nhookstride destinations update DESTINATION_UUID --pause\nhookstride destinations update DESTINATION_UUID --resume'}</CodeBlock>
        <p>Creation can return the destination signing secret once, including in JSON mode. Save it securely at creation time. Avoid piping that output to logs or shared CI artifacts; use the dashboard to rotate or manage credentials.</p>
      </ClientGuideSection>
      <ClientGuideSection id="send" title="Send and inspect an event">
        <p><strong>Live delivery:</strong> <code>events send</code> transmits a real webhook to your selected active destination. Select a disposable receiver first, and supply a project delivery key at the hidden prompt or through the environment-specific secret variable (<code>HOOKSTRIDE_DEV_API_KEY</code> or <code>HOOKSTRIDE_PRODUCTION_API_KEY</code>).</p>
        <CodeBlock id="cli-send-json" copyLabel="Copy sample payload">{JSON.stringify({order_id:"12345", status:"paid"}, null, 2)}</CodeBlock>
        <p>Save the JSON as <code>order.json</code>. CLI 1.2.0 accepts a JSON object file up to 64 KiB with API v1 or 256 KiB with API v2. A custom event type is optional; the default is <code>webhook.test</code>.</p>
        <CodeBlock id="cli-send-event" copyLabel="Copy send and inspect commands">{"hookstride --env production events send DESTINATION_UUID --type order.paid --payload-file order.json --idempotency-key order-12345-paid --wait --timeout 120\nhookstride --env production events show EVENT_UUID\nhookstride --env production events list --status failed"}</CodeBlock>
        <p>Without <code>--wait</code>, acceptance is not delivery. With <code>--wait</code>, the CLI polls until delivered, failed, or the configured timeout (5–600 seconds). A timeout is not cancellation. Save the returned ID and use <code>events show</code> to inspect it; do not blindly submit a second event. The CLI uses an idempotency key on both API versions, generating one unless you supply <code>--idempotency-key</code>. If submission is uncertain, reuse the same origin, API version, idempotency key and unchanged data. If polling fails after acceptance, the CLI retains the accepted ID and any generated key and exits nonzero; inspect that event rather than starting a new send. HTTP 429 means non-acceptance; the CLI never automatically retries an uncertain send or falls back to another version.</p>
      </ClientGuideSection>
      <ClientGuideSection id="observability" title="Delivery insights, search and exports">
        <CodeBlock id="cli-metrics" copyLabel="Copy delivery inspection commands">{'hookstride status --pipeline\nhookstride stats\nhookstride metrics --days 7\nhookstride events list --page 1 --origin api --status failed --search order.paid\nhookstride --json events export --status failed --type order.paid > failed-events.json'}</CodeBlock>
        <ul className="list-disc space-y-1 pl-5">
          <li><code>status</code> checks current API readiness; <code>--pipeline</code> adds the worker check, not a historical uptime or successful delivery guarantee.</li>
          <li><code>stats</code> includes pending events. Metrics supports 1, 7 or 30 UTC days, with queue backlog separately from completed delivery measurements.</li>
          <li>JSON exports contain up to 200 matching events and redacted attempts. Narrow filters when truncated and protect the files as private data.</li>
        </ul>
      </ClientGuideSection>
      <ClientGuideSection id="incoming" title="Incoming sources and routing">
        <p>Inspect the existing project configuration without displaying stored signing secrets. Availability and authorization follow the workspace plan and role.</p>
        <CodeBlock id="cli-incoming" copyLabel="Copy incoming inspection commands">{"hookstride incoming sources\nhookstride incoming routes\nhookstride incoming bindings\nhookstride incoming registration-keys\nhookstride incoming --help"}</CodeBlock>
        <p>Use the dashboard or the role-scoped action discovery interface for supported changes. Use <code>hookstride --help</code> for commands supported by your installed release.</p>
      </ClientGuideSection>
      <ClientGuideSection id="actions" title="Preview and apply supported actions">
        <p>Inspect the current backend’s action list and authorized context before preparing an input file. A preview does not execute the action. For a replay, store the event ID in a private non-secret JSON file.</p>
        <CodeBlock id="cli-actions" copyLabel="Copy action discovery commands">{"hookstride actions list\nhookstride actions context\nhookstride actions workspaces"}</CodeBlock>
        <CodeBlock id="cli-replay-json" copyLabel="Copy replay JSON">{JSON.stringify({event_id:"EVENT_UUID"},null,2)}</CodeBlock>
        <CodeBlock id="cli-replay" copyLabel="Copy preview and apply replay commands">{"hookstride --project PROJECT_UUID actions preview event.replay --input-file replay.json\nhookstride --project PROJECT_UUID actions apply event.replay --input-file replay.json"}</CodeBlock>
        <p>Apply generates a fresh preview and requests confirmation. In scripts, only use <code>--confirm</code> after explicitly reviewing the action and its target. Manual replay can consume the applicable event allowance. Billing purchases and credential administration stay in the dashboard.</p>
      </ClientGuideSection>
      <ClientGuideSection id="automation" title="Scripting, settings and account information">
        <CodeBlock id="cli-scripting" copyLabel="Copy script and account commands">{"hookstride --help\nhookstride events send --help\nhookstride --json projects list\nhookstride --project PROJECT_UUID --json events list --status failed\nhookstride --no-color destinations list\nhookstride keys list\nhookstride billing status\nhookstride billing history\nhookstride config show"}</CodeBlock>
        <p>Use <code>--json</code> for machine-readable responses and check the process exit status before consuming output. API key listings are masked; billing history retains recorded currency. The CLI does not save the Control token or delivery key in its settings file.</p>
      </ClientGuideSection>
      <ClientGuideSection id="v2-development" title="API v2 in development">
        <span id="v2-candidate" className="block scroll-mt-24" aria-hidden="true" />
        <p>CLI 1.2.0 selects API v2 for development by default. Verify the endpoint with your installed CLI; v2 readiness is checked alongside control readiness. With a matching development project and delivery key, send to a disposable active destination you control. Save the example JSON above as <code>order.json</code>.</p>
        <CodeBlock id="cli-v2-status" copyLabel="Copy v2 readiness command">{"hookstride --env dev --api-version v2 --json status"}</CodeBlock>
        <CodeBlock id="cli-v2-send-event" copyLabel="Copy v2 development send command">{"hookstride --env dev --api-version v2 --project PROJECT_UUID events send DESTINATION_UUID --type order.paid --payload-file order.json --idempotency-key order-12345-paid --wait --timeout 120"}</CodeBlock>
        <p>API v2 accepts JSON object files up to 256 KiB and negotiates held credit receipts (HTTP 202), preserving the accepted event ID and hold deadline. Expired held events are not delivered or charged. Reuse the same origin, version and idempotency key with unchanged data after uncertain submission. A polling error or timeout is not cancellation. See <Link href="/docs#credit-metering" className="guide-link">credit metering &amp; delivery continuity</Link>.</p>
        <p>Production currently uses API v1 by default. The production Go v2 health endpoint is available. Published CLI 1.2.0 still defaults to v1 in production. Choose v2 explicitly only for a confirmed compatible project and API operation. Development-only held-credit behavior and new device login are not production claims.</p>
      </ClientGuideSection>
      <ClientGuideSection id="troubleshooting" title="Troubleshooting">
        <div className="error-table-wrap"><table className="error-table"><thead><tr><th scope="col">Problem</th><th scope="col">What to check</th></tr></thead><tbody>
          <tr><td>Command not found</td><td>Installer executable directory in PATH; reopen the terminal.</td></tr>
          <tr><td>401 / 403</td><td>Correct environment, credential type, role and project scope.</td></tr>
          <tr><td>404 on a known operation</td><td>Check the installed client’s API version and resource scope. Do not assume the origin supports another API version.</td></tr>
          <tr><td>Accepted, but not delivered</td><td>Inspect the returned event ID, destination status and receiver HTTP attempts.</td></tr>
          <tr><td>API unavailable</td><td>Check status, the service status page and current API version. The v1 status command does not prove v2 readiness. Select a compatible v2 origin to check its v2 health.</td></tr>
        </tbody></table></div>
        <p>For persistent issues, contact <Link href="/support" className="guide-link">Support</Link> with the project and event IDs, UTC time and HTTP status. Do not share private payloads or credentials. <Link href="/docs/reference#errors" className="guide-link">Errors &amp; limits</Link> · <Link href="/docs/sdks" className="guide-link">Language SDKs</Link>.</p>
      </ClientGuideSection>
    </DocsClientPage>
  );
}
