"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";

import catalog from "@/data/api-catalog.json";

const guideLinks = [
  ["overview", "Overview"], ["concepts", "What & why"], ["event-use-cases", "Use cases"],
  ["realtime-boundary", "When to use Hookstride"], ["quickstart", "Quickstart"],
  ["send-events", "Send events"], ["receive-webhooks", "Receive webhooks"],
  ["provider-credentials", "Optional provider connections"], ["authentication", "Authentication"],
  ["inbound-routing", "Inbound routing"], ["webhook-security", "Signing & retries"],
];
const endpointId = (method: string, path: string) =>
  "endpoint-" + method.toLowerCase() + "-" + path.replace(/[^a-z0-9]+/gi, "-").replace(/^-|-$/g, "").toLowerCase();

export function DocsShell({ children, reference = false }: { children: ReactNode; reference?: boolean }) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const pathname = usePathname();
  const prefix = reference ? "/docs" : "";
  useEffect(() => {
    try {
      const saved = localStorage.getItem("webhook-docs-theme");
      if (saved === "dark" || saved === "light") root.current?.setAttribute("data-theme", saved);
    } catch { /* storage disabled */ }
  }, []);

  async function copyFromPage(event: React.MouseEvent<HTMLDivElement>) {
    const clicked = event.target as HTMLElement;
    const button = clicked.closest<HTMLButtonElement>("[data-copy-target]");
    if (!button) return;
    const source = document.getElementById(button.dataset.copyTarget || "");
    if (!source) return;
    const original = button.textContent;
    try {
      await navigator.clipboard.writeText(source.textContent?.trim() || "");
      button.textContent = "Copied!";
    } catch {
      button.textContent = "Copy failed";
    }
    window.setTimeout(() => { button.textContent = original; }, 1500);
  }
  function toggleTheme() {
    const element = root.current;
    if (!element) return;
    const next = element.getAttribute("data-theme") === "dark" ? "light" : "dark";
    element.setAttribute("data-theme", next);
    try { localStorage.setItem("webhook-docs-theme", next); } catch { /* storage may be unavailable */ }
  }
  return <div className="docs-app app-shell" ref={root} data-theme="light" onClickCapture={copyFromPage}>
    <a className="skip-link" href="#main">Skip to main content</a>
    <aside className={"sidebar" + (open ? " is-open" : "")} id="docs-navigation" aria-label="Documentation navigation">
      <Link href="/docs" className="brand" aria-label="Hookstride documentation" onClick={()=>setOpen(false)}>
        <span className="brand-mark" aria-hidden="true">W<span>.</span></span>
        <span><strong>HOOKSTRIDE</strong><small>WEBHOOK INFRASTRUCTURE</small></span>
      </Link>
      <div className="sidebar-meta"><span className="live-dot" aria-hidden="true" /> Developer documentation <span className="version-pill">v1</span></div>
      <nav className="side-nav" aria-label="On this page">
        <div className="nav-caption">Start here</div>
        {guideLinks.map(([id, label])=><a key={id} className="nav-link" href={prefix + "#" + id}
          onClick={()=>setOpen(false)}>{label}</a>)}
        <div className="nav-caption space-above">API reference</div>
        <Link className="nav-link nav-heading" href="/docs/reference" onClick={()=>setOpen(false)}>Complete API reference</Link>
        {["webhook","ingress","control"].map(group=><div key={group}>
          <Link className="nav-link nav-heading" href={"/docs/reference#" + group} onClick={()=>setOpen(false)}>
            {group==="webhook"?"Webhook delivery API":group==="ingress"?"Incoming webhook gateway":"Account Control API"}
          </Link>
          {catalog.endpoints.filter(e=>e.group===group).map(endpoint=><Link
            key={endpoint.method+endpoint.path} className="nav-endpoint"
            href={"/docs/reference#"+endpointId(endpoint.method,endpoint.path)} onClick={()=>setOpen(false)}>
            <span className={"nav-method "+endpoint.method.toLowerCase()}>{endpoint.method}</span>
            <span>{endpoint.title}</span>
          </Link>)}
        </div>)}
        <div className="nav-caption space-above">Resources</div>
        <Link className="nav-link" href="/how-it-works">How Hookstride works ↗</Link>
        <Link className="nav-link" href="/dashboard">Dashboard ↗</Link>
        <Link className="nav-link" href="/support">Support ↗</Link>
      </nav>
      <div className="sidebar-footer"><span className="footer-icon">↗</span>
        <span>Built for reliable delivery.<br/><strong>Durable by design.</strong></span></div>
    </aside>
    <div className="content-shell">
      <header className="topbar">
        <button className="icon-btn mobile-menu" type="button" aria-controls="docs-navigation"
          aria-expanded={open} aria-label="Toggle documentation navigation" onClick={()=>setOpen(!open)}>☰</button>
        <div className="breadcrumbs">Documentation <span>/</span> <strong>{pathname==="/docs/reference"?"API Reference":"Overview"}</strong></div>
        <div className="topbar-actions">
          <Link href="/dashboard" className="topbar-link">Dashboard <span aria-hidden="true">↗</span></Link>
          <button className="icon-btn theme-toggle" type="button" aria-label="Toggle light and dark mode"
            title="Toggle light and dark mode" onClick={toggleTheme}>◐</button>
        </div>
      </header>
      {children}
    </div>
  </div>;
}
