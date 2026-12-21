import Link from "next/link";
import type { ReactNode } from "react";
import { CookieNotice } from "@/components/cookie-notice";
import { ThemeToggle } from "@/components/theme-toggle";
import { PublicProductNav, PublicDevelopersNav } from "@/components/public-explore-nav";
import { StatusAnnouncement } from "@/components/status-announcement";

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

      <header className="sticky top-0 z-40 min-h-16 border-b border-zinc-800/80 bg-[#09090b]/90 backdrop-blur-md">
        <div className="mx-auto flex min-h-16 max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-2 sm:px-6">
          <Link
            href="/"
            className="inline-flex shrink-0 items-center gap-2.5 text-sm font-semibold tracking-tight text-zinc-50"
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

          <nav className="order-3 flex w-full items-center justify-between gap-3 text-xs text-zinc-400 md:order-none md:w-auto md:gap-5" aria-label="Main navigation">
            <PublicProductNav />
            <PublicDevelopersNav />
            <Link href="/pricing" className="hover:text-zinc-100 transition-colors">Pricing</Link>
            <Link href="/support" className="hover:text-zinc-100 transition-colors">Support</Link>
          </nav>

          <div className="flex shrink-0 items-center gap-2 sm:gap-3">
            <ThemeToggle className="public-theme-toggle" />
            <Link
              href="/login"
              className="text-xs text-zinc-300 transition-colors hover:text-zinc-50 sm:text-sm"
            >
              Sign in
            </Link>
            <Link
              href="/login?signup=1"
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#ff8b65] px-2.5 py-2 text-xs sm:text-sm font-semibold text-[#172532] transition-colors hover:bg-[#ff9b79]"
            >
              Get started <span aria-hidden="true">→</span>
            </Link>
          </div>
        </div>
      </header>

      <div className="flex-1">{children}</div>

      <footer className="border-t border-zinc-800/80 bg-[#09090b]">
        <div className="mx-auto flex max-w-6xl flex-col items-start justify-between gap-4 px-6 py-6 text-xs text-zinc-500 sm:flex-row sm:items-center">
          <div>
          <p>Hookstride — Bidirectional webhook delivery &amp; replay.</p>
          <div style={{backgroundColor:"#09090b",borderRadius:8,padding:4,marginTop:8,maxWidth:"100%"}}>
            <iframe src="https://status.hookstride.com/badge?theme=dark" title="Hookstride production status" width={250} height={30} loading="lazy" referrerPolicy="no-referrer" sandbox="allow-scripts allow-same-origin allow-popups" style={{display:"block",border:0,colorScheme:"normal",maxWidth:"100%",flexShrink:0}} />
          </div>
          </div>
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
            <Link href="/security" className="hover:text-zinc-200 transition-colors">
              Security model
            </Link>
            <a
              href="https://status.hookstride.com/"
              className="hover:text-zinc-200 transition-colors"
            >
              Service status
            </a>
            <Link href="/terms" className="hover:text-zinc-200 transition-colors">
              Terms
            </Link>
            <Link href="/billing-policy" className="hover:text-zinc-200 transition-colors">Billing &amp; refunds</Link>
            <Link href="/acceptable-use" className="hover:text-zinc-200 transition-colors">Acceptable use</Link>
            <Link href="/cookies" className="hover:text-zinc-200 transition-colors">Cookies</Link>
            <Link href="/data-processing" className="hover:text-zinc-200 transition-colors">Data processing</Link>
            <Link href="/subprocessors" className="hover:text-zinc-200 transition-colors">Service providers</Link>
            <Link href="/security-policy" className="hover:text-zinc-200 transition-colors">Security policy</Link>
            <Link href="/docs/reference" className="hover:text-zinc-200 transition-colors">API reference</Link>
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
