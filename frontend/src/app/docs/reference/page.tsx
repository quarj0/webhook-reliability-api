import type { Metadata } from "next";
import Link from "next/link";

import catalog from "@/data/api-catalog.json";

export const metadata: Metadata = { title: "Complete API reference" };

const groups = [
  { id: "webhook", title: "Webhook delivery API", description: "Project API key authentication." },
  { id: "ingress", title: "Incoming webhook gateway", description: "Optional provider signature verification and routing." },
  { id: "control", title: "Account Control API", description: "Separate control token authentication and workspace management." },
];

export default function ReferencePage() {
  return <div><header className="wrap flex flex-wrap items-center gap-5 py-7">
    <Link href="/" className="brand mr-auto">HOOKSTRIDE<span>.</span></Link>
    <Link href="/docs" className="text-sm">Quickstart</Link>
    <Link href="/dashboard" className="btn secondary">Dashboard</Link>
  </header><main className="wrap pb-24">
    <p className="mt-12 text-sm uppercase tracking-widest text-emerald-300">API reference · {catalog.version}</p>
    <h1 className="mt-4 text-4xl font-bold">Endpoints and request formats</h1>
    <p className="muted mt-5 max-w-3xl leading-8">Explore the versioned Django API contracts.
      Control tokens and project API keys are different credentials. The optional incoming
      gateway is available only when enabled in your deployment.</p>
    <nav className="mt-8 flex flex-wrap gap-3 text-sm">
      {groups.map(group=><a href={"#"+group.id} key={group.id} className="btn secondary">{group.title}</a>)}
    </nav>
    {groups.map(group=><section key={group.id} id={group.id} className="mt-12">
      <h2 className="text-2xl font-bold">{group.title}</h2>
      <p className="muted mb-6 mt-2">{group.description}</p>
      <div className="space-y-4">
        {catalog.endpoints.filter(endpoint=>endpoint.group===group.id).map(endpoint=><details
          key={endpoint.method+endpoint.path} className="panel overflow-hidden p-5">
          <summary className="flex cursor-pointer flex-wrap items-center gap-3">
            <span className="rounded bg-slate-800 px-2 py-1 font-mono text-xs font-semibold text-emerald-300">{endpoint.method}</span>
            <code className="break-all text-sm">{endpoint.path}</code>
            <span className="muted ml-auto text-sm">{endpoint.title}</span>
          </summary>
          <div className="mt-5 border-t border-slate-700 pt-5">
            <p className="muted leading-7">{endpoint.description}</p>
            <p className="muted mt-3 text-sm">Authorization: {endpoint.auth === "none" ? "None" : endpoint.auth === "project" ? "Project API key" : endpoint.auth === "registration" ? "Scoped registration key" : "Control token"}</p>
            <p className="muted mt-1 text-sm">Success HTTP status: {endpoint.status}</p>
            {endpoint.body !== null&&<><h3 className="mt-5 font-semibold">Example request JSON</h3>
              <pre className="mt-3 overflow-x-auto rounded-lg bg-slate-950 p-4 text-xs leading-6">{JSON.stringify(endpoint.body,null,2)}</pre></>}
            <h3 className="mt-5 font-semibold">Example response</h3>
            <pre className="mt-3 overflow-x-auto rounded-lg bg-slate-950 p-4 text-xs leading-6">{endpoint.response === null?"204 No Content":JSON.stringify(endpoint.response,null,2)}</pre>
          </div>
        </details>)}
      </div>
    </section>)}
    <p className="muted mt-12 text-sm">Examples are illustrative, not live credentials.
      Signature validation and retry behavior are explained in the <Link className="underline" href="/docs">quickstart</Link>.</p>
  </main></div>;
}
