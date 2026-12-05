import Link from "next/link";
import type { ReactNode } from "react";
import { ThemeToggle } from "@/components/theme-toggle";
import { CookieNotice } from "@/components/cookie-notice";
import { StatusAnnouncement } from "@/components/status-announcement";

export function PublicShell({ children }: { children: ReactNode }) {
  return (
    <div className="public-site">
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <StatusAnnouncement />
      <header className="site-header">
        <div className="container header-inner">
          <Link href="/" className="site-brand" aria-label="Hookstride home">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src="/mark.svg" alt="" width={37} height={37} />
            <span>
              Hookstride<span className="brand-dot">.</span>
            </span>
          </Link>
          <nav className="site-nav" aria-label="Main navigation">
            <Link href="/how-it-works">How it works</Link>
            <Link href="/#pricing">Pricing</Link>
            <Link href="/integrations">Integrations</Link>
            <Link href="/docs">Documentation</Link>
            <Link href="/support">Contact</Link>
          </nav>
          <div className="header-actions">
            <ThemeToggle className="public-theme-toggle" />
            <Link href="/login" className="login-link">
              Sign in
            </Link>
            <Link href="/login" className="button button-dark header-cta">
              Get started <span aria-hidden="true">↗</span>
            </Link>
          </div>
        </div>
      </header>
      {children}
      <footer className="site-footer">
        <div className="container footer-inner">
          <div>
            <Link href="/" className="footer-brand">
              Hookstride<span>.</span>
            </Link>
            <p>Signed webhook delivery, retries, and routing for your applications.</p>
            {/* The footer stays dark in both site themes. Match its background. */}
            <iframe
              src="https://status.hookstride.com/badge?theme=dark"
              title="Hookstride production status"
              width={250}
              height={30}
              loading="lazy"
              referrerPolicy="no-referrer"
              sandbox="allow-scripts allow-same-origin allow-popups"
              style={{
                display: "block",
                border: 0,
                colorScheme: "normal",
                maxWidth: "100%",
                marginTop: 12,
                flexShrink: 0,
              }}
            />
            <a
              className="mt-4 inline-flex"
              href="https://saasearch.io/product/hookstride?utm_source=badge&utm_medium=referral&utm_campaign=featured_badge&ref=saasearch"
              target="_blank"
              rel="noopener"
            >
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src="https://saasearch.io/api/badge/hookstride?theme=light"
                alt="Featured on SaaSearch"
                style={{ height: 48, width: "auto" }}
              />
            </a>
          </div>
          <nav aria-label="Resources">
            <Link href="/how-it-works">How it works</Link>
            <Link href="/integrations">Integrations &amp; routing</Link>
            <Link href="/docs">Webhook documentation</Link>
            <Link href="/docs/reference">API reference</Link>
            <a href="https://status.hookstride.com/">Service status</a>
            <Link href="/support">Support</Link>
          </nav>
          <nav aria-label="Legal and policies">
            <Link href="/terms">Terms</Link>
            <Link href="/privacy">Privacy</Link>
            <Link href="/billing-policy">Billing &amp; refunds</Link>
            <Link href="/acceptable-use">Acceptable use</Link>
            <Link href="/cookies">Cookies</Link>
            <Link href="/data-processing">Data processing</Link>
            <Link href="/subprocessors">Service providers</Link>
            <Link href="/security-policy">Security</Link>
          </nav>
        </div>
      </footer>
      <CookieNotice />
    </div>
  );
}
