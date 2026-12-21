"use client";

import React, { Fragment, useEffect, useState } from "react";
import Link from "next/link";
import { Menu, X, ArrowUpRight, BookOpen } from "lucide-react";
import catalog from "@/data/api-catalog.json";
import { toEndpointId } from "@/lib/docs-endpoint-id";

type DocsSection = [href: string, label: string];

const GUIDES: DocsSection[] = [
  ["/docs#overview", "Overview"],
  ["/docs#concepts", "What & why"],
  ["/docs#quickstart", "Quickstart"],
  ["/docs#cli-console", "CLI & console"],
  ["/docs#language-sdks", "Language SDKs"],
  ["/docs#send-events", "Send events"],
  ["/docs#receive-webhooks", "Receive webhooks"],
  ["/docs#provider-credentials", "Provider connections"],
  ["/docs#authentication", "Authentication"],
  ["/docs#api-key-scopes", "API key scopes"],
  ["/docs#inbound-routing", "Inbound routing"],
  ["/docs#webhook-security", "Signing & retries"],
  ["/docs#delivery-recovery", "Recovery & diagnostics"],
];

const API_GROUPS: DocsSection[] = [
  ["/docs#webhook", "Webhook delivery API"],
  ["/docs#ingress", "Incoming gateway"],
  ["/docs#control", "Account Control API"],
  ["/docs#legacy", "Legacy v1 configuration"],
];



const METHOD_BADGE: Record<string, string> = {
  get: "text-sky-400 bg-sky-500/10 border-sky-500/20",
  post: "text-emerald-400 bg-emerald-500/10 border-emerald-500/20",
  put: "text-amber-300 bg-amber-500/10 border-amber-500/20",
  patch: "text-amber-300 bg-amber-500/10 border-amber-500/20",
  delete: "text-rose-400 bg-rose-500/10 border-rose-500/20",
};

export function DocsShell({
  children,
  reference = false,
}: {
  children: React.ReactNode;
  reference?: boolean;
}) {
  const [navOpen, setNavOpen] = useState(false);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setNavOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    const app = document.querySelector<HTMLElement>(".docs-app");
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const applyTheme = () => {
      if (app) app.dataset.theme = media.matches ? "dark" : "light";
    };
    applyTheme();
    media.addEventListener("change", applyTheme);
    return () => media.removeEventListener("change", applyTheme);
  }, []);

  const closeNav = () => setNavOpen(false);

  return (
    <div className="docs-app min-h-screen bg-[#09090b] text-zinc-100 selection:bg-indigo-500/30">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-lg focus:bg-orange-500 focus:px-3 focus:py-2 focus:text-xs focus:text-white"
      >
        Skip to main content
      </a>

      {/* Top Navigation */}
      <header className="sticky top-0 z-40 border-b border-zinc-800/80 bg-[#09090b]/90 backdrop-blur">
        <div className="mx-auto flex h-16 max-w-360 items-center justify-between px-4 sm:px-6">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setNavOpen((open) => !open)}
              aria-label="Toggle documentation menu"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-zinc-800 bg-[#111113] text-zinc-300 lg:hidden"
            >
              {navOpen ? <X className="h-4 w-4" /> : <Menu className="h-4 w-4" />}
            </button>
            <Link href="/" className="flex items-center gap-2.5">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src="/mark.svg" alt="" width={28} height={28} className="h-7 w-7 rounded-lg" />
              <span className="text-sm font-semibold tracking-tight text-zinc-100">
                Hookstride<span className="text-[#ff8b65]">.</span>
              </span>
            </Link>
            <span className="hidden text-zinc-700 sm:inline">/</span>
            <Link
              href="/docs"
              className="hidden items-center gap-1.5 font-mono text-xs text-zinc-400 hover:text-zinc-100 sm:inline-flex"
            >
              <BookOpen className="h-3.5 w-3.5 text-orange-400" />
              Docs
            </Link>
            <span className="hidden rounded-full border border-orange-500/30 bg-orange-500/10 px-2 py-0.5 font-mono text-[10px] text-orange-300 md:inline">
              {catalog.version}
            </span>
          </div>

          <nav className="hidden items-center gap-5 text-xs text-zinc-400 md:flex">
            <Link href="/integrations" className="hover:text-zinc-100">Integrations</Link>
            <Link href="/pricing" className="hover:text-zinc-100">Pricing</Link>
            <Link href="/compare" className="hover:text-zinc-100">Compare</Link>
            <Link href="/docs/reference" className={reference ? "font-medium text-zinc-100" : "hover:text-zinc-100"}>
              API Reference
            </Link>
            <Link href="/docs/performance" className="hover:text-zinc-100">
              Performance
            </Link>
          </nav>

          <Link
            href="/dashboard"
            className="inline-flex items-center gap-1 rounded-lg bg-orange-500 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-orange-400"
          >
            Dashboard
            <ArrowUpRight className="h-3.5 w-3.5" />
          </Link>
        </div>
      </header>

      <div className="mx-auto flex max-w-360">
        {/* Mobile Backdrop */}
        {navOpen && (
          <div
            className="fixed inset-0 z-30 bg-black/70 lg:hidden"
            onClick={closeNav}
          />
        )}

        {/* Sidebar */}
        <aside
          className={`fixed inset-y-0 left-0 z-40 w-72 overflow-y-auto border-r border-zinc-800/80 bg-[#0c0c0e] px-4 py-6 transition-transform lg:sticky lg:top-16 lg:z-0 lg:block lg:h-[calc(100vh-4rem)] lg:translate-x-0 ${
            navOpen ? "translate-x-0" : "-translate-x-full"
          }`}
          aria-label="Documentation navigation"
        >
          <div className="space-y-6 text-xs">
            <div>
              <div className="mb-2 px-2 font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                Guides
              </div>
              <nav className="space-y-0.5">
                {GUIDES.map(([href, label]) => (
                  <Link
                    key={href}
                    href={href}
                    onClick={closeNav}
                    className="block rounded-lg px-2.5 py-1.5 text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100 transition-colors"
                  >
                    {label}
                  </Link>
                ))}
              </nav>
            </div>

            <div>
              <div className="mb-2 px-2 font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                API Reference
              </div>
              <nav className="space-y-1">
                {API_GROUPS.map(([href, label]) => {
                  const groupId = href.split("#")[1];
                  const endpoints = reference
                    ? catalog.endpoints.filter((e) => e.group === groupId)
                    : [];
                  return (
                    <Fragment key={href}>
                      <Link
                        href={href}
                        onClick={closeNav}
                        className="block rounded-lg px-2.5 py-1.5 font-medium text-zinc-200 hover:bg-zinc-900"
                      >
                        {label}
                      </Link>
                      {endpoints.map((entry) => {
                        const m = entry.method.toLowerCase();
                        return (
                          <a
                            key={`${groupId}-${entry.method}-${entry.path}`}
                            href={`#${toEndpointId(entry.method, entry.path)}`}
                            onClick={closeNav}
                            className="flex items-center gap-2 rounded-lg px-2.5 py-1 text-[11px] text-zinc-400 hover:bg-zinc-900/70 hover:text-zinc-100"
                          >
                            <span
                              className={`shrink-0 rounded border px-1 py-0.5 font-mono text-[9px] font-semibold uppercase ${
                                METHOD_BADGE[m] ?? "border-zinc-700 bg-zinc-900 text-zinc-400"
                              }`}
                            >
                              {entry.method}
                            </span>
                            <span className="truncate">{entry.title}</span>
                          </a>
                        );
                      })}
                    </Fragment>
                  );
                })}
              </nav>
            </div>

            <div className="border-t border-zinc-800/80 pt-4">
              <div className="mb-2 px-2 font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                Resources
              </div>
              <nav className="space-y-0.5">
                <Link href="/docs/performance" onClick={closeNav} className="block rounded-lg px-2.5 py-1.5 text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100">
                  Intake performance ↗
                </Link>
                <Link href="/integrations" onClick={closeNav} className="block rounded-lg px-2.5 py-1.5 text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100">
                  100+ Live sources ↗
                </Link>
                <Link href="/support" onClick={closeNav} className="block rounded-lg px-2.5 py-1.5 text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100">
                  Support ↗
                </Link>
              </nav>
            </div>
          </div>
        </aside>

        {/* Main Content */}
        <div className="min-w-0 flex-1 px-4 py-10 sm:px-8 lg:px-12">
          {children}
        </div>
      </div>
    </div>
  );
}
