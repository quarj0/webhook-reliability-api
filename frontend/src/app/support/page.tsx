import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = { title: "Support" };

export default function SupportPage() {
  const email = process.env.NEXT_PUBLIC_HOOKSTRIDE_SUPPORT_EMAIL;
  return <div><header className="wrap flex items-center justify-between py-7">
    <Link className="brand" href="/">HOOKSTRIDE<span>.</span></Link>
    <Link href="/dashboard" className="btn secondary">Dashboard</Link>
  </header><main className="wrap max-w-4xl py-20">
    <p className="text-sm uppercase tracking-widest text-emerald-300">Support</p>
    <h1 className="mt-5 text-4xl font-bold">Help with Hookstride</h1>
    <p className="muted mt-5 leading-8">For integration questions, failed deliveries, team access
      or a project billing query, start with the docs or inspect the affected project dashboard.
      Never share API keys, one-time verification codes or signing secrets in a support request.</p>
    <div className="grid-cards mt-9">
      <Link className="panel block p-7" href="/docs">
        <h2 className="text-lg font-bold">API integration</h2>
        <p className="muted mt-3">Credentials, signatures, retries and request examples.</p></Link>
      <Link className="panel block p-7" href="/dashboard">
        <h2 className="text-lg font-bold">Delivery diagnostics</h2>
        <p className="muted mt-3">Event attempts, routing configuration and account details.</p></Link>
    </div>
    {email ? <p className="panel mt-8 p-7">For account and billing enquiries, contact
      <a className="ml-2 underline" href={"mailto:"+email}>{email}</a>.</p>
    : <p className="muted mt-8">A verified service support address must be configured
      before commercial release.</p>}
  </main></div>;
}
