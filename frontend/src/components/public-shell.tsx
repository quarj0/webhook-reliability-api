import Link from "next/link";
import type { ReactNode } from "react";
import { CookieNotice } from "@/components/cookie-notice";
import { StatusAnnouncement } from "@/components/status-announcement";

const publicNavigation = [
  ["/how-it-works", "How it works"],
  ["/integrations", "Integrations"],
  ["/#pricing", "Pricing"],
  ["/docs", "Docs"],
  ["/compare", "Compare"],
] as const;

export function PublicShell({ children }: { children: ReactNode }) {
  return (
    <div className="public-site public-shell min-h-screen bg-[#09090b] text-zinc-100 flex flex-col">
      <a
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-lg focus:bg-[#ff8b65] focus:px-3 focus:py-2 focus:text-xs focus:font-semibold focus:text-[#172532]"
        href="#main"
      >
        Skip to content
      </a>

      <StatusAnnouncement />

      <header className="sticky top-0 z-40 h-16 border-b border-zinc-800/80 bg-[#09090b]/90 backdrop-blur-md">
        <div className="public-header-inner mx-auto flex h-full max-w-6xl items-center justify-between gap-3 px-4 sm:px-6">
          <Link
            href="/"
            className="public-header-brand inline-flex shrink-0 items-center gap-2.5 text-sm font-semibold tracking-tight text-zinc-50"
            aria-label="Hookstride home"
          >
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src="/mark.svg"
              alt=""
              width={28}
              height={28}
              className="h-7 w-7 rounded-lg"
            />
            <span>Hookstride<span className="text-[#ff8b65]">.</span></span>
          </Link>

          <nav
            className="hidden items-center gap-6 text-sm text-zinc-400 md:flex"
            aria-label="Main navigation"
          >
            {publicNavigation.map(([href, label]) => (
              <Link key={href} href={href} className="hover:text-zinc-100 transition-colors">
                {label}
              </Link>
            ))}
          </nav>

          <div className="public-header-actions flex shrink-0 items-center gap-2 sm:gap-3">
            <Link
              href="/login"
              className="public-header-sign-in hidden text-sm text-zinc-300 transition-colors hover:text-zinc-50 sm:inline-flex"
            >
              Sign in
            </Link>
            <Link
              href="/login?signup=1"
              className="public-header-cta inline-flex items-center gap-1.5 rounded-lg bg-[#ff8b65] px-3.5 py-2 text-sm font-semibold text-[#172532] transition-colors hover:bg-[#ff9b79]"
            >
              Get started <span aria-hidden="true">→</span>
            </Link>
            <details className="public-mobile-nav md:hidden">
              <summary aria-label="Open site navigation">
                <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                  <path d="M4 6h16M4 12h16M4 18h16" />
                </svg>
              </summary>
              <nav aria-label="Mobile navigation">
                {publicNavigation.map(([href, label]) => <Link key={href} href={href}>{label}</Link>)}
                <Link href="/login">Sign in</Link>
              </nav>
            </details>
          </div>
        </div>
      </header>

      <div className="flex-1">{children}</div>

      <footer className="border-t border-zinc-800/80 bg-[#09090b]">
        <div className="mx-auto flex max-w-6xl flex-col items-start justify-between gap-4 px-6 py-6 text-xs text-zinc-500 sm:flex-row sm:items-center">
          <p>Hookstride — Bidirectional webhook delivery &amp; replay.</p>
          <nav
            aria-label="Footer navigation"
            className="flex flex-wrap items-center gap-5"
          >

            <Link href="/tools" className="hover:text-zinc-200 transition-colors">
              Tools
            </Link>
            <Link href="/support" className="hover:text-zinc-200 transition-colors">
              Support
            </Link>
            <a
              href="https://discord.gg/G9TPsSbcrf"
              target="_blank"
              rel="noopener noreferrer"
              className="hover:text-zinc-200 transition-colors"
            >
              Discord
            </a>
            <a
              href="https://status.hookstride.com/"
              className="hover:text-zinc-200 transition-colors"
            >
              Status
            </a>
            <Link href="/terms" className="hover:text-zinc-200 transition-colors">
              Terms
            </Link>
            <Link href="/privacy" className="hover:text-zinc-200 transition-colors">
              Privacy
            </Link>
          </nav>
        </div>
      </footer>

      <CookieNotice />
    </div>
  );
}
