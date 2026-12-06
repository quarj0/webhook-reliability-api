import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";
import Link from "next/link";
import { PublicShell } from "@/components/public-shell";
import { SupportContactForm } from "@/components/support-contact-form";

export const metadata: Metadata = publicMetadata(
  "Contact Hookstride \u2014 Developer Support",
  "Contact Hookstride about webhook integrations, account access, billing, security and privacy.",
  "/support",
);
type SupportPageProps = { searchParams: Promise<{ topic?: string }> };

export default async function SupportPage({ searchParams }: SupportPageProps) {
  const { topic } = await searchParams;
  const supportEmail = process.env.NEXT_PUBLIC_HOOKSTRIDE_SUPPORT_EMAIL?.trim();

  return (
    <PublicShell>
      <main id="main">
        <section className="contact-hero">
          <div className="container contact-hero-grid">
            <div>
              <span className="eyebrow">CONTACT HOOKSTRIDE</span>
              <h1>
                We&apos;re here to help
                <br />
                you keep events moving.
              </h1>
              <p>
                Questions about an integration, your workspace, or a billing
                issue? Reach out through our support channel and include the
                details that will help us investigate.
              </p>
              <div className="contact-hero-actions">
                <a className="button button-dark" href="#send-message">
                  Send a message <span aria-hidden="true">↗</span>
                </a>
                <Link className="button button-outline" href="/docs">
                  Explore API docs →
                </Link>
              </div>
            </div>
            <div className="contact-hero-aside">
              <span className="contact-aside-label">BEFORE YOU CONTACT US</span>
              <h2>A few useful details speed up troubleshooting.</h2>
              <p>
                Include your project name, event ID, relevant HTTP status or a
                short description of the problem. Leave out passwords, API
                secrets, recovery codes and sensitive customer payloads.
              </p>
              <div className="contact-hero-note">
                <span aria-hidden="true">◎</span>
                <span>
                  For account recovery, we&apos;ll verify ownership before
                  making security-sensitive changes.
                </span>
              </div>
            </div>
          </div>
        </section>
        <section className="contact-main container">
          <div className="contact-topline">
            <div>
              <span className="eyebrow">SUPPORT CHANNELS</span>
              <h2>How can we help?</h2>
            </div>
            <p>
              Choose the topic that best matches your request. Use the form
              below for a workspace-specific enquiry.
            </p>
          </div>
          <div className="contact-topic-grid">
            <article className="contact-topic">
              <span className="contact-topic-icon">01</span>
              <h3>API &amp; integrations</h3>
              <p>
                Destinations,{" "}
                <Link href="/docs#payload-transformation">payload formats</Link>,
                signing, retries and API integration questions.
              </p>
              <Link href="/docs#quickstart">Read integration docs →</Link>
            </article>
            <article className="contact-topic">
              <span className="contact-topic-icon">02</span>
              <h3>Accounts &amp; billing</h3>
              <p>
                Workspace access, payment issues, plans and account recovery
                requests.
              </p>
              <a href="#send-message">Contact support →</a>
            </article>
            <article className="contact-topic">
              <span className="contact-topic-icon">03</span>
              <h3>Security &amp; privacy</h3>
              <p>
                Report a concern or ask about data handling, access or
                retention.
              </p>
              <Link href="/security-policy">Security reporting policy →</Link>
            </article>
          </div>
          <div className="contact-workspace" id="send-message">
            <div className="contact-form-column">
              <SupportContactForm
                initialTopic={topic === "mfa-recovery" ? "account" : topic}
              />
            </div>
            <aside className="contact-side-column">
              <div className="contact-detail-card">
                <span className="eyebrow">SUPPORT INFORMATION</span>
                <h3>Contact details</h3>
                {supportEmail ? (
                  <>
                    <p>
                      Prefer email? You can reach the support mailbox directly.
                    </p>
                    <a
                      className="contact-address"
                      href={"mailto:" + supportEmail}
                    >
                      {supportEmail} ↗
                    </a>
                  </>
                ) : (
                  <>
                    <p>
                      Use the support form on this page for integration,
                      account, billing, or security questions.
                    </p>
                    <a className="contact-address" href="#send-message">
                      Send a support request ↗
                    </a>
                  </>
                )}
              </div>
              <div className="contact-detail-card">
                <span className="eyebrow">HELPFUL RESOURCES</span>
                <h3>Find answers faster</h3>
                <Link href="/how-it-works">
                  What Hookstride does <span aria-hidden="true">↗</span>
                </Link>
                <Link href="/docs#receive-webhooks">
                  Build a webhook receiver <span aria-hidden="true">↗</span>
                </Link>
                <Link href="/docs#provider-credentials">
                  Where API keys belong <span aria-hidden="true">↗</span>
                </Link>
                <Link href="/terms">
                  Service terms <span aria-hidden="true">↗</span>
                </Link>
                <Link href="/billing-policy">
                  Billing and refunds <span aria-hidden="true">↗</span>
                </Link>
                <Link href="/security-policy">
                  Report a vulnerability <span aria-hidden="true">↗</span>
                </Link>
              </div>
            </aside>
          </div>
        </section>
      </main>
    </PublicShell>
  );
}
