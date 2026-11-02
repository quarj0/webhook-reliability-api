import type { Metadata } from "next";
import Link from "next/link";
import { DocsShell } from "@/components/docs-shell";
import catalog from "@/data/api-catalog.json";

export const metadata: Metadata = { title: "Complete API reference" };

const groups = [
  { id:"webhook",title:"Webhook delivery API",description:"Project API key authentication." },
  { id:"ingress",title:"Incoming webhook gateway",description:"Optional signature verification and routing." },
  { id:"control",title:"Account Control API",description:"Workspace and project administration with a separate control token." },
];
const endpointId = (method:string,path:string) =>
  "endpoint-"+method.toLowerCase()+"-"+path.replace(/[^a-z0-9]+/gi,"-").replace(/^-|-$/g,"").toLowerCase();

export default function ReferencePage() {
  return <DocsShell reference><main className="main-inner hs-docs-reference" id="main">
    <section className="doc-section reference" id="reference">
      <div className="section-heading"><div>
        <span className="section-overline">API REFERENCE · {catalog.version}</span>
        <h1 className="hs-ref-title">Endpoints and request formats</h1>
        <p>Everything you need to integrate, manage, and troubleshoot. Project API keys and short-lived control tokens are different credentials.</p>
      </div></div>
      <div className="reference-toolbar">
        <label className="search-box"><span aria-hidden="true">⌕</span>
          <input id="endpoint-search" type="search" placeholder="Find an endpoint..."
            autoComplete="off" aria-label="Search API endpoints" /><kbd>/</kbd>
        </label>
        <span className="endpoint-count" id="endpoint-count" aria-live="polite">{catalog.endpoints.length} endpoints</span>
      </div>
      {groups.map(group=><div className="endpoint-group" id={group.id} data-endpoint-group key={group.id}>
        <div className="group-header"><div><h2>{group.title}</h2><p>{group.description}</p></div><span className="group-rule"/></div>
        {catalog.endpoints.filter(endpoint=>endpoint.group===group.id).map(endpoint=>
          <details className="endpoint-card" data-endpoint-card
            data-search={[endpoint.method,endpoint.path,endpoint.title,endpoint.description].join(" ").toLowerCase()}
            id={endpointId(endpoint.method,endpoint.path)} key={endpoint.method+endpoint.path}>
            <summary><span className={"method method-"+endpoint.method.toLowerCase()}>{endpoint.method}</span>
              <span className="endpoint-summary"><strong>{endpoint.path}</strong><small>{endpoint.title}</small></span>
              <span className="endpoint-chevron" aria-hidden="true">⌄</span></summary>
            <div className="endpoint-detail">
              <div className="endpoint-overview"><div>
                <span className="tag">{endpoint.status} response</span><h3>{endpoint.title}</h3>
                <p>{endpoint.description}</p></div>
                <div className="auth-badge">{endpoint.auth==="none"?"Public":endpoint.auth==="project"?"Project key":endpoint.auth==="registration"?"Registration key":"Control token"}</div>
              </div>
              <div className="endpoint-columns">
                <div><div className="code-header"><span>Request body</span></div>
                  {endpoint.body===null?<div className="no-body">No JSON request body required.</div>:
                    <pre className="json-preview"><code>{JSON.stringify(endpoint.body,null,2)}</code></pre>}
                  <div className="code-header response-head"><span>Example response <b>{endpoint.status}</b></span></div>
                  <pre className="json-preview"><code>{endpoint.response===null?"204 No Content":JSON.stringify(endpoint.response,null,2)}</code></pre>
                </div>
                <div><div className="snippet-head"><span>cURL example</span>
                  <button type="button" data-copy-target={endpointId(endpoint.method,endpoint.path)+"-curl"} className="mini-copy">Copy</button></div>
                  <pre className="json-preview"><code id={endpointId(endpoint.method,endpoint.path)+"-curl"}>{[
                    "curl -X "+endpoint.method+" 'https://api.example.com"+endpoint.path+"'",
                    endpoint.auth==="none"?"":'  -H "Authorization: Bearer $'+(endpoint.auth==="project"?"HOOKSTRIDE_API_KEY":"HOOKSTRIDE_CONTROL_TOKEN")+'"',
                    endpoint.body===null?"":'  -H "Content-Type: application/json"',
                    endpoint.body===null?"":"  -d '"+JSON.stringify(endpoint.body)+"'",
                  ].filter(Boolean).join(" \\\n")}</code></pre>
                </div>
              </div>
            </div>
          </details>)}
      </div>)}
      <p id="no-results" className="no-results" hidden>No matching endpoints. Try a different method, path or keyword.</p>
    </section>
    <section className="doc-section" id="errors">
      <div className="section-heading"><div><span className="section-overline">ERRORS</span>
        <h2>Errors &amp; limits</h2><p>Predictable HTTP responses help integrations recover safely.</p></div></div>
      <div className="error-table-wrap"><table className="error-table"><thead><tr><th>Status</th><th>Meaning</th><th>Action</th></tr></thead>
        <tbody>{[
          ["400","Invalid request or parameters","Correct the body, filter or URL."],
          ["401","Invalid or expired credentials","Check your bearer token or API key."],
          ["403","Insufficient permissions","Use an appropriately authorized role."],
          ["404","Unknown or inaccessible resource","Check the ID and project scope."],
          ["409","Idempotency conflict","Use new idempotency data or replay a terminal event."],
          ["429","Quota or rate limit exceeded","Wait for reset or review plan usage."],
        ].map(([status,meaning,action])=><tr key={status}><td>{status}</td><td>{meaning}</td><td>{action}</td></tr>)}</tbody>
      </table></div>
      <p className="muted-caption">Examples are illustrative and never contain real API keys.
        <Link href="/docs" className="guide-link">Read the signing and retry guide →</Link></p>
    </section>
  </main></DocsShell>;
}
