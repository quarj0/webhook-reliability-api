import Link from "next/link";
import type { ReactNode } from "react";
import { ThemeToggle } from "@/components/theme-toggle";
import { CookieNotice } from "@/components/cookie-notice";
import { StatusAnnouncement } from "@/components/status-announcement";
import { PublicExploreNav } from "@/components/public-explore-nav";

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
            <Link href="/pricing">Pricing</Link>
            <Link href="/integrations">Integrations</Link>
            <Link href="/docs">Documentation</Link>
            <Link href="/support">Contact</Link>
            <PublicExploreNav />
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
          <div className="footer-intro">
            <Link href="/" className="footer-brand">
              Hookstride<span>.</span>
            </Link>
            <p>Reliable webhook infrastructure for event-driven applications.</p>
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
          </div>
          <nav className="footer-group footer-product" aria-label="Product and docs">
            <h2>Product &amp; docs</h2>
            <ul>
              <li>
                <Link href="/how-it-works">How it works</Link>
              </li>
              <li>
                <Link href="/integrations">Integrations &amp; routing</Link>
              </li>
              <li>
                <Link href="/docs">Developer docs</Link>
              </li>
              <li><Link href="/docs/cli">CLI &amp; console</Link></li>
              <li><Link href="/docs/sdks">Language SDKs</Link>
              </li>
              <li>
                <Link href="/docs/reference">API reference</Link>
              </li>
              <li><Link href="/security">Security model</Link></li>
              <li><Link href="/tools">Developer tools</Link></li>
              <li><Link href="/use-cases">Use cases</Link></li>
              <li><Link href="/guides/at-least-once-delivery-and-idempotency">Delivery and idempotency guide</Link></li>
              <li>
                <Link href="/compare">Compare</Link>
              </li>
            </ul>
          </nav>
          <nav className="footer-group footer-community" aria-label="Support and community">
            <h2>Support &amp; community</h2>
            <ul>
              <li>
                <a href="https://status.hookstride.com/">Service status</a>
              </li>
              <li>
                <Link href="/support">Support</Link>
              </li>
              <li><Link href="/changelog">Changelog</Link>
              </li>
              <li>
                <a href="https://discord.gg/G9TPsSbcrf" target="_blank" rel="noopener noreferrer">
                  Discord community
                </a>
              </li>
            </ul>
          </nav>
          <nav className="footer-group footer-policies" aria-label="Policies">
            <h2>Policies</h2>
            <ul>
              <li>
                <Link href="/terms">Terms</Link>
              </li>
              <li>
                <Link href="/privacy">Privacy</Link>
              </li>
              <li>
                <Link href="/billing-policy">Billing &amp; refunds</Link>
              </li>
              <li>
                <Link href="/acceptable-use">Acceptable use</Link>
              </li>
              <li>
                <Link href="/cookies">Cookies</Link>
              </li>
              <li>
                <Link href="/data-processing">Data processing</Link>
              </li>
              <li>
                <Link href="/subprocessors">Service providers</Link>
              </li>
              <li>
                <Link href="/security-policy">Security</Link>
              </li>
            </ul>
          </nav>
        </div>
      </footer>
      <CookieNotice />
    </div>
  );
}
