"use client";

import Link from "next/link";
import { useState } from "react";
import type { ReactNode } from "react";

export function DocsShell({ children, reference = false }: { children: ReactNode; reference?: boolean }) {
  const [open, setOpen] = useState(false);
  const sections = reference
    ? [["#webhook","Webhook delivery API"],["#ingress","Incoming webhook gateway"],["#control","Account Control API"]]
    : [["#quickstart","Quickstart"],["#authentication","API keys"],["#receive-webhooks","Receive webhooks"],["#retries","Retries"],["#ingress","Incoming gateway"],["#control","Account API"]];
  return <div className="docs-app">
    <a className="skip-link" href="#main">Skip to content</a>
    <aside className={"docs-sidebar" + (open ? " open" : "")} aria-label="Documentation navigation">
      <Link className="docs-brand" href="/docs"><span className="docs-brand-mark">W<span>.</span></span>
        <span><strong>HOOKSTRIDE</strong><small>WEBHOOK INFRASTRUCTURE</small></span></Link>
      <div className="docs-sidebar-meta"><span className="docs-live-dot"/> Developer documentation <span className="docs-version">v1</span></div>
      <nav className="docs-side-nav" aria-label="On this page">
        <div className="docs-nav-caption">START HERE</div>
        <Link href="/docs" className="docs-nav-link">Overview</Link>
        <Link href="/how-it-works" className="docs-nav-link">What &amp; why</Link>
        <div className="docs-nav-caption">REFERENCE</div>
        {sections.map(([href,name])=><a href={href} key={href} className="docs-nav-link" onClick={()=>setOpen(false)}>{name}</a>)}
        <div className="docs-nav-caption">RESOURCES</div>
        <Link href="/docs/reference" className="docs-nav-link">Complete API reference</Link>
        <Link href="/dashboard" className="docs-nav-link">Developer console ↗</Link>
        <Link href="/support" className="docs-nav-link">Support ↗</Link>
      </nav>
      <div className="docs-sidebar-footer">Reliable delivery for the events that matter.</div>
    </aside>
    <div className="docs-content">
      <header className="docs-topbar">
        <button className="docs-menu" type="button" onClick={()=>setOpen(v=>!v)} aria-expanded={open} aria-label="Toggle documentation navigation">☰</button>
        <div className="docs-breadcrumb"><Link href="/">Hookstride</Link><span> / </span><Link href="/docs">Docs</Link><span> / </span>{reference ? "API reference" : "Overview"}</div>
        <div className="docs-actions"><Link href="/how-it-works">How it works ↗</Link><Link href="/dashboard">Dashboard ↗</Link></div>
      </header>
      <div className="docs-page">{children}</div>
    </div>
  </div>;
}
