"use client";

import React, { Fragment, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Menu, X, ArrowUpRight, BookOpen } from "lucide-react";
import catalog from "@/data/api-catalog.json";
import { toEndpointId } from "@/lib/docs-endpoint-id";

type DocsSection = [href: string, label: string];

const GUIDES: DocsSection[] = [
  ["/docs#overview", "Overview"],
  ["/docs#concepts", "What & why"],
  ["/docs#event-use-cases", "Use cases"],
  ["/docs#quickstart", "Quickstart"],
  ["/docs/cli", "CLI & console"],
  ["/docs/sdks", "Language SDKs"],
  ["/docs#authentication", "Authentication & API key scopes"],
  ["/docs#provider-credentials", "Provider connections"],
  ["/docs#inbound-routing", "Inbound routing"],
  ["/docs#webhook-security", "Signing & retries"],
  ["/docs#send-events", "Send events"],
  ["/docs#receive-webhooks", "Receive webhooks"],
  ["/docs#delivery-recovery", "Recovery & diagnostics"],
  ["/docs#credit-metering", "Credits & continuity"],
];

const API_GROUPS: DocsSection[] = [
  ["/docs#webhook", "Webhook delivery API"],
  ["/docs#ingress", "Incoming gateway"],
  ["/docs#control", "Account Control API"],
];



const METHOD_BADGE: Record<string, string> = {
  get: "text-sky-400 bg-sky-500/10 border-sky-500/20",
  post: "text-emerald-400 bg-emerald-500/10 border-emerald-500/20",
  put: "text-amber-300 bg-amber-500/10 border-amber-500/20",
  patch: "text-amber-300 bg-amber-500/10 border-amber-500/20",
  delete: "text-rose-400 bg-rose-500/10 border-rose-500/20",
};

function applyEndpointFilter(term: string) {
  const selected = (facet: string) => document.querySelector<HTMLButtonElement>(
    `[data-doc-facet="${facet}"][aria-pressed="true"]`,
  )?.value || "all";
  const method = selected("method");
  const auth = selected("auth");
  let visible = 0;
  for (const card of document.querySelectorAll<HTMLElement>(
    ".docs-app [data-endpoint-card]",
  )) {
    card.hidden = !(card.dataset.search || "").includes(term) ||
      (method !== "all" && card.dataset.method !== method) ||
      (auth !== "all" && card.dataset.auth !== auth);
    if (!card.hidden) visible++;
  }
  for (const group of document.querySelectorAll<HTMLElement>(
    ".docs-app [data-endpoint-group]",
  )) {
    const count = group.querySelectorAll("[data-endpoint-card]:not([hidden])").length;
    group.hidden = count === 0;
    const badge = group.querySelector("[data-endpoint-group-count]");
    if (badge) badge.textContent = `${count} ${count === 1 ? "route" : "routes"}`;
  }
  const count = document.getElementById("endpoint-count");
  if (count)
    count.textContent =
      visible + (visible === 1 ? " endpoint" : " endpoints");
  const empty = document.getElementById("no-results");
  if (empty) empty.hidden = visible !== 0;
}

function revealEndpoint(target: HTMLElement | null) {
  if (!target) return;
  if (!(target instanceof HTMLDetailsElement)) return;
  if (target.matches("[data-endpoint-card]") && (target.hidden || target.closest("[data-endpoint-group]")?.hasAttribute("hidden"))) {
    const search = document.getElementById("endpoint-search") as HTMLInputElement | null;
    if (search) search.value = "";
    for (const button of document.querySelectorAll<HTMLButtonElement>("[data-doc-facet]")) {
      button.setAttribute("aria-pressed", String(button.value === "all"));
    }
    applyEndpointFilter("");
  }
  target.open = true;
}

export function DocsShell({
  children,
  reference = false,
  topic,
}: {
  children: React.ReactNode;
  reference?: boolean;
  topic?: { title: string; path: string; sections: ReadonlyArray<readonly [string, string]> };
}) {
  const [navOpen, setNavOpen] = useState(false);

  const shellRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      if (shellRef.current) shellRef.current.dataset.theme = media.matches ? "dark" : "light";
    };
    apply();
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, []);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setNavOpen(false);
        const search = document.getElementById("endpoint-search");
        if (search instanceof HTMLInputElement && document.activeElement === search) {
          search.value = "";
          applyEndpointFilter("");
          search.blur();
        }
      }
      if (
        event.key === "/" &&
        reference &&
        !(event.target instanceof HTMLInputElement) &&
        !(event.target instanceof HTMLTextAreaElement) &&
        !(
          event.target instanceof HTMLElement && event.target.isContentEditable
        ) &&
        !event.altKey &&
        !event.ctrlKey &&
        !event.metaKey
      ) {
        const search = document.getElementById(
          "endpoint-search",
        ) as HTMLInputElement | null;
        if (search) {
          event.preventDefault();
          search.focus();
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [reference]);

  useEffect(() => {
    function expandHash() {
      let id = "";
      try {
        id = decodeURIComponent(window.location.hash.slice(1));
      } catch {
        return;
      }
      const target = id ? document.getElementById(id) : null;
      revealEndpoint(target);
      // Guide content is always visible. Align the addressed section after
      // rendering, including direct links and rapid consecutive fragment changes.
      if (target) {
        const hash = window.location.hash;
        requestAnimationFrame(() => {
          if (target.isConnected && window.location.hash === hash) {
            target.scrollIntoView({ block: "start", behavior: "instant" });
          }
        });
      }
    }
    expandHash();
    window.addEventListener("hashchange", expandHash);
    return () => window.removeEventListener("hashchange", expandHash);
  }, [reference]);
  async function handleCopy(event: React.MouseEvent<HTMLDivElement>) {
    const target = event.target as HTMLElement;
    const anchor = target.closest<HTMLAnchorElement>("a[href]");
    if (anchor && event.button === 0 && !event.metaKey && !event.ctrlKey &&
        !event.shiftKey && !event.altKey && anchor.origin === window.location.origin &&
        anchor.pathname === window.location.pathname && anchor.search === window.location.search &&
        anchor.hash) {
      try {
        const section = document.getElementById(decodeURIComponent(anchor.hash.slice(1)));
        revealEndpoint(section);
      } catch {
        // Ignore malformed fragments; normal navigation still applies.
      }
    }
    const facet = target.closest<HTMLButtonElement>("[data-doc-facet]");
    const reset = target.closest<HTMLButtonElement>("[data-doc-reset]");
    if (facet || reset) {
      const search = document.getElementById("endpoint-search") as HTMLInputElement | null;
      if (reset && search) search.value = "";
      for (const button of document.querySelectorAll<HTMLButtonElement>("[data-doc-facet]")) {
        if (reset || button.dataset.docFacet === facet?.dataset.docFacet)
          button.setAttribute("aria-pressed", String(reset ? button.value === "all" : button === facet));
      }
      applyEndpointFilter(search?.value.toLowerCase().trim() || "");
      return;
    }
    const tab = target.closest<HTMLButtonElement>("[data-snippet-tab]");
    if (tab) {
      const card = tab.closest(".endpoint-card");
      if (!card) return;
      const language = tab.dataset.snippetTab;
      card
        .querySelectorAll<HTMLButtonElement>("[data-snippet-tab]")
        .forEach((button) => {
          const active = button === tab;
          button.classList.toggle("active", active);
          button.setAttribute("aria-pressed", String(active));
        });
      card
        .querySelectorAll<HTMLElement>("[data-snippet]")
        .forEach((snippet) => {
          snippet.hidden = snippet.dataset.snippet !== language;
        });
      return;
    }
    const permalink = target.closest<HTMLButtonElement>("[data-copy-endpoint-link]");
    if (permalink?.dataset.copyEndpointLink) {
      const url = new URL(window.location.href);
      url.hash = permalink.dataset.copyEndpointLink;
      try {
        await navigator.clipboard.writeText(url.toString());
        permalink.title = "Link copied";
      } catch {
        permalink.title = "Copy failed";
      }
      window.setTimeout(() => permalink.removeAttribute("title"), 1500);
      return;
    }
    const button = target.closest<HTMLButtonElement>(
      "[data-copy-target], [data-copy-snippet]",
    );
    if (!button) return;
    const source = button.dataset.copySnippet
      ? button
          .closest(".endpoint-card")
          ?.querySelector<HTMLElement>("[data-snippet]:not([hidden]) code")
      : document.getElementById(button.dataset.copyTarget || "");
    if (!source) return;
    const originalTitle = button.getAttribute("aria-label") || "Copy";
    try {
      await navigator.clipboard.writeText(source.textContent?.trim() || "");
      button.dataset.copyState = "copied";
      button.title = "Copied!";
    } catch {
      button.dataset.copyState = "failed";
      button.title = "Copy failed";
    }
    window.setTimeout(() => {
      delete button.dataset.copyState;
      button.title = originalTitle;
    }, 1500);
  }
  function filterEndpoints(event: React.FormEvent<HTMLDivElement>) {
    const input = event.target as HTMLElement;
    if (input.id !== "endpoint-search") return;
    applyEndpointFilter((input as HTMLInputElement).value.toLowerCase().trim());
  }

  const closeNav = () => setNavOpen(false);

  return (
    <div className="docs-app docs-redesign min-h-screen bg-[#09090b] text-zinc-100 selection:bg-indigo-500/30" ref={shellRef}
      onClickCapture={handleCopy} onInputCapture={filterEndpoints}>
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
              aria-label={navOpen ? "Close documentation menu" : "Open documentation menu"}
              aria-expanded={navOpen}
              aria-controls="docs-navigation-sidebar"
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
              {topic ? "Clients" : catalog.version}
            </span>
          </div>

          <nav className="hidden items-center gap-5 text-xs text-zinc-400 md:flex" aria-label="Documentation resources">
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
            aria-hidden="true"
          />
        )}

        {/* Sidebar */}
        <aside
          id="docs-navigation-sidebar"
          className={`fixed inset-y-0 left-0 z-40 w-72 overflow-y-auto border-r border-zinc-800/80 bg-[#0c0c0e] px-4 py-6 transition-transform lg:sticky lg:top-16 lg:z-0 lg:block lg:h-[calc(100vh-4rem)] lg:translate-x-0 ${
            navOpen ? "visible translate-x-0" : "invisible -translate-x-full lg:visible"
          }`}
          aria-label="Documentation navigation"
        >
          {navOpen && <button type="button" aria-label="Close sidebar" onClick={closeNav} className="mb-3 rounded-md border border-zinc-800 p-2 text-zinc-300 lg:hidden"><X className="h-4 w-4" aria-hidden="true" /></button>}
          <div className="space-y-6 text-xs">
            {topic && (
              <div>
                <div className="mb-2 px-2 font-mono text-[10px] uppercase tracking-wider text-zinc-500">{topic.title}</div>
                <nav className="space-y-0.5" aria-label="On this page">
                  {topic.sections.map(([id, label]) => (
                    <a key={id} href={`#${id}`} onClick={closeNav} className="block rounded-lg px-2.5 py-1.5 text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100">{label}</a>
                  ))}
                </nav>
              </div>
            )}
            <div>
              <div className="mb-2 px-2 font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                Guides
              </div>
              <nav className="space-y-0.5" aria-label="Documentation sections">
                {GUIDES.map(([href, label]) => (
                  <Link
                    key={href}
                    href={href}
                    onClick={closeNav}
                    aria-current={href === topic?.path ? "page" : undefined}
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
              <nav className="space-y-1" aria-label="API reference sections">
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
                            className="nav-endpoint flex items-center gap-2 rounded-lg px-2.5 py-1 text-[11px] text-zinc-400 hover:bg-zinc-900/70 hover:text-zinc-100"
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
                  Integration catalog ↗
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
