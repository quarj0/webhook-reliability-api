"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import catalog from "@/data/api-catalog.json";

type DocsSection = [href: string, label: string];

const guides: DocsSection[] = [
  ["/docs#overview", "Overview"],
  ["/docs#concepts", "What & why"],
  ["/docs#use-cases", "Use cases"],
  ["/docs#quickstart", "Quickstart"],
  ["/docs#send-events", "Send events"],
  ["/docs#receive-webhooks", "Receive webhooks"],
  ["/docs#authentication", "Authentication"],
  ["/docs#retries", "Signing & retries"],
  ["/docs#ingress", "Inbound routing"],
];
const apiGroups: DocsSection[] = [
  ["/docs/reference#webhook", "Webhook delivery API"],
  ["/docs/reference#ingress", "Incoming gateway"],
  ["/docs/reference#control", "Account Control API"],
];

export function DocsShell({ children, reference = false }: { children: ReactNode; reference?: boolean }) {
  const [navOpen, setNavOpen] = useState(false);
  const [theme, setTheme] = useState<"light" | "dark">("light");

  useEffect(() => {
    try {
      const saved = localStorage.getItem("webhook-docs-theme");
      if (saved === "light" || saved === "dark") setTheme(saved);
    } catch { /* Private browsing may disable storage. */ }
  }, []);
  useEffect(() => {
    try { localStorage.setItem("webhook-docs-theme", theme); } catch { /* optional preference */ }
  }, [theme]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setNavOpen(false);
      if (event.key === "/" && reference && !(event.target instanceof HTMLInputElement)
        && !(event.target instanceof HTMLTextAreaElement)
        && !(event.target instanceof HTMLElement && event.target.isContentEditable)
        && !event.altKey && !event.ctrlKey && !event.metaKey) {
        const search = document.getElementById("endpoint-search") as HTMLInputElement | null;
        if (search) { event.preventDefault(); search.focus(); }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [reference]);

  return <div className={"docs-app" + (navOpen ? " nav-open" : "")} data-theme={theme}>
    <a className="skip-link" href="#main">Skip to main content</a>
    <div className="app-shell">
      <aside className="sidebar" id="sidebar" aria-label="Documentation navigation">
        <Link className="brand" href="/docs" onClick={()=>setNavOpen(false)} aria-label="Hookstride documentation">
          <span className="brand-mark" aria-hidden="true">W<span>.</span></span>
          <span><strong>HOOKSTRIDE</strong><small>WEBHOOK INFRASTRUCTURE</small></span>
        </Link>
        <div className="sidebar-meta"><span className="live-dot" aria-hidden="true" /> Developer documentation
          <span className="version-pill">{catalog.version}</span></div>
        <nav className="side-nav" aria-label="Documentation sections">
          <div className="nav-caption">Start here</div>
          {guides.map(([href,label])=><Link href={href} key={href} className="nav-link"
             onClick={()=>setNavOpen(false)}>{label}</Link>)}
          <div className="nav-caption space-above">API reference</div>
          {apiGroups.map(([href,label])=><Link href={href} key={href} className="nav-link nav-heading"
             onClick={()=>setNavOpen(false)}>{label}</Link>)}
          {reference && catalog.endpoints.slice(0, 12).map((entry, i)=>
            <a className="nav-endpoint" key={entry.path+entry.method}
              href={"#endpoint-"+i} onClick={()=>setNavOpen(false)}>
              <span className={"nav-method "+entry.method.toLowerCase()}>{entry.method}</span>
              <span>{entry.title}</span>
            </a>)}
          <div className="nav-caption space-above">Resources</div>
          <Link className="nav-link" href="/how-it-works" onClick={()=>setNavOpen(false)}>How Hookstride works ↗</Link>
          <Link className="nav-link" href="/dashboard" onClick={()=>setNavOpen(false)}>Dashboard ↗</Link>
          <Link className="nav-link" href="/support" onClick={()=>setNavOpen(false)}>Support ↗</Link>
        </nav>
        <div className="sidebar-footer"><span className="footer-icon">↗</span><span>Built for reliable<br/><strong>delivery. Durable by design.</strong></span></div>
      </aside>
      <div className="content-shell">
        <header className="topbar">
          <button className="icon-btn mobile-menu" type="button"
            aria-controls="sidebar" aria-expanded={navOpen} aria-label="Toggle navigation"
            onClick={()=>setNavOpen(open=>!open)}>☰</button>
          <div className="breadcrumbs">Documentation <span>/</span> <strong>{reference ? "API Reference" : "Overview"}</strong></div>
          <div className="topbar-actions">
            <Link className="topbar-link" href="/dashboard">Dashboard <span aria-hidden="true">↗</span></Link>
            <button className="icon-btn theme-toggle" type="button"
              aria-label={theme==="dark" ? "Switch to light mode" : "Switch to dark mode"}
              title={theme==="dark" ? "Switch to light mode" : "Switch to dark mode"}
              onClick={()=>setTheme(value=>value==="light" ? "dark" : "light")}>◐</button>
          </div>
        </header>
        {children}
      </div>
    </div>
  </div>;
}
