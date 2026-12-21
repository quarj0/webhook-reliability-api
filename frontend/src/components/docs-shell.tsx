"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ThemeToggle, useHookstrideTheme } from "@/components/theme-toggle";
import type { ReactNode } from "react";
import catalog from "@/data/api-catalog.json";

type DocsSection = [href: string, label: string];

const guides: DocsSection[] = [
  ["/docs#overview", "Overview"],
  ["/docs#concepts", "What & why"],
  ["/docs#event-use-cases", "Use cases"],
  ["/docs#quickstart", "Quickstart"],
  ["/docs#interactive-workbench", "Interactive examples"],
  ["/docs#cli-console", "CLI & console"],
  ["/docs#language-sdks", "Language SDKs"],
  ["/docs#send-events", "Send events"],
  ["/docs#receive-webhooks", "Receive webhooks"],
  ["/docs#provider-credentials", "Optional provider connections"],
  ["/docs#authentication", "Authentication"],
  ["/docs#api-key-scopes", "API key scopes"],
  ["/docs#webhook-security", "Signing & retries"],
  ["/docs#delivery-recovery", "Recovery & diagnostics"],
  ["/docs#inbound-routing", "Inbound routing"],
];
const apiGroups: DocsSection[] = [
  ["/docs#webhook", "Webhook delivery API"],
  ["/docs#ingress", "Incoming gateway"],
  ["/docs#control", "Account Control API"],
];

function applyEndpointFilter(term: string) {
  let visible = 0;
  for (const card of document.querySelectorAll<HTMLElement>(
    ".docs-app [data-endpoint-card]",
  )) {
    card.hidden = !(card.dataset.search || "").includes(term);
    if (!card.hidden) visible++;
  }
  for (const group of document.querySelectorAll<HTMLElement>(
    ".docs-app [data-endpoint-group]",
  )) {
    group.hidden = !group.querySelector("[data-endpoint-card]:not([hidden])");
  }
  const count = document.getElementById("endpoint-count");
  if (count)
    count.textContent =
      visible + (visible === 1 ? " endpoint" : " endpoints");
  const empty = document.getElementById("no-results");
  if (empty) empty.hidden = visible !== 0;
}

function revealEndpoint(target: HTMLElement | null) {
  if (!(target instanceof HTMLDetailsElement)) return;
  if (target.matches("[data-endpoint-card]") && (target.hidden || target.closest("[data-endpoint-group]")?.hasAttribute("hidden"))) {
    const search = document.getElementById("endpoint-search") as HTMLInputElement | null;
    if (search) search.value = "";
    applyEndpointFilter("");
  }
  target.open = true;
}

export function DocsShell({
  children,
  reference = false,
}: {
  children: ReactNode;
  reference?: boolean;
}) {
  const [navOpen, setNavOpen] = useState(false);
  const { theme } = useHookstrideTheme();
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setNavOpen(false);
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

  return (
    <div
      className={"docs-app" + (navOpen ? " nav-open" : "")}
      data-theme={theme}
      onClickCapture={handleCopy}
      onInputCapture={filterEndpoints}
    >
      <a className="skip-link" href="#main">
        Skip to main content
      </a>
      <div className="app-shell">
        <aside
          className="sidebar"
          id="sidebar"
          aria-label="Documentation navigation"
        >
          <button
            type="button"
            className="docs-nav-close"
            data-hs-docs-close=""
            aria-label="Close documentation menu"
            onClick={() => setNavOpen(false)}
          >
            ×
          </button>
          <Link
            className="brand"
            href="/docs"
            onClick={() => setNavOpen(false)}
            aria-label="Hookstride documentation"
          >
            <span className="brand-mark" aria-hidden="true">
              W<span>.</span>
            </span>
            <span>
              <strong>HOOKSTRIDE</strong>
              <small>WEBHOOK INFRASTRUCTURE</small>
            </span>
          </Link>
          <div className="sidebar-meta">
            <span className="live-dot" aria-hidden="true" /> Developer
            documentation
            <span className="version-pill">{catalog.version}</span>
          </div>
          <nav className="side-nav" aria-label="Documentation sections">
            <div className="nav-caption">Start here</div>
            {guides.map(([href, label]) => (
              <Link
                href={href}
                key={href}
                className="nav-link"
                onClick={() => setNavOpen(false)}
              >
                {label}
              </Link>
            ))}
            <div className="nav-caption space-above">API reference</div>
            {apiGroups.flatMap(([href, label]) => [
              <Link
                href={href}
                key={href}
                className="nav-link nav-heading"
                onClick={() => setNavOpen(false)}
              >
                {label}
              </Link>,
              ...(reference
                ? catalog.endpoints
                    .filter((entry) => entry.group === href.split("#")[1])
                    .map((entry) => (
                      <a
                        className="nav-endpoint"
                        key={entry.path + entry.method}
                        href={
                          "#endpoint-" +
                          entry.method.toLowerCase() +
                          "-" +
                          entry.path
                            .replace(/[^a-z0-9]+/gi, "-")
                            .replace(/^-|-$/g, "")
                            .toLowerCase()
                        }
                        onClick={() => setNavOpen(false)}
                      >
                        <span
                          className={"nav-method " + entry.method.toLowerCase()}
                        >
                          {entry.method}
                        </span>
                        <span>{entry.title}</span>
                      </a>
                    ))
                : []),
            ])}
            <div className="nav-caption space-above">Resources</div>
            <Link className="nav-link" href="/docs/performance" onClick={() => setNavOpen(false)}>
              Intake performance ↗
            </Link>
            <Link className="nav-link" href="/tools" onClick={() => setNavOpen(false)}>
              Developer tools ↗
            </Link>
            <Link
              className="nav-link"
              href="/how-it-works"
              onClick={() => setNavOpen(false)}
            >
              How Hookstride works ↗
            </Link>
            <Link
              className="nav-link"
              href="/dashboard"
              onClick={() => setNavOpen(false)}
            >
              Dashboard ↗
            </Link>
            <Link
              className="nav-link"
              href="/support"
              onClick={() => setNavOpen(false)}
            >
              Support ↗
            </Link>
          </nav>
          <div className="sidebar-footer">
            <span className="footer-icon">↗</span>
            <span>
              Built for reliable
              <br />
              <strong>delivery. Durable by design.</strong>
            </span>
          </div>
        </aside>
        <div className="content-shell">
          <header className="topbar">
            <button
              className="icon-btn mobile-menu"
              data-hs-docs-menu=""
              type="button"
              aria-controls="sidebar"
              aria-expanded={navOpen}
              aria-label="Toggle navigation"
              onClick={() => setNavOpen((open) => !open)}
            >
              ☰
            </button>
            <div className="breadcrumbs">
              Documentation <span>/</span>{" "}
              <strong>{reference ? "API Reference" : "Overview"}</strong>
            </div>
            <div className="topbar-actions">
              <Link className="topbar-link" href="/dashboard">
                Dashboard <span aria-hidden="true">↗</span>
              </Link>
              <ThemeToggle className="icon-btn" />
            </div>
          </header>
          {children}
        </div>
      </div>
    </div>
  );
}
