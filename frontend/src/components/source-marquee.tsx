import Link from "next/link";
import styles from "./source-marquee.module.css";

const FEATURED_SOURCES = [
  "Stripe",
  "Paystack",
  "Shopify",
  "GitHub",
  "Flutterwave",
  "Twilio",
  "Slack",
  "Linear",
  "HubSpot",
  "SendGrid",
  "PayPal",
  "GitLab",
  "Clerk",
  "Supabase",
  "Razorpay",
  "Adyen",
  "Notion",
  "Vercel",
  "Monnify",
  "Mailgun",
] as const;

export function SourceMarquee() {
  const repeated = [...FEATURED_SOURCES, ...FEATURED_SOURCES];

  return (
    <section
      className={styles.marqueeSection}
      aria-labelledby="native-sources-heading"
    >
      <div className="container">
        <div className={styles.header}>
          <div className={styles.copy}>
            <span className={styles.eyebrow} id="native-sources-heading">
              100+ native incoming webhook sources in our catalog
            </span>
            <p>
              Payments, commerce, developer tools, messaging, identity, and
              productivity — available sources are verified automatically before routing.
            </p>
          </div>
          <Link href="/login" className={styles.cta}>
            Sign in to explore available sources →
          </Link>
        </div>
      </div>

      <div className={styles.viewport} role="region" aria-label="Featured source catalog entries" tabIndex={0}>
        <div className={styles.track}>
          {repeated.map((provider, index) => (
            <span
              key={`${provider}-${index}`}
              className={styles.pill}
              aria-hidden={index >= FEATURED_SOURCES.length}
            >
              <span className={styles.pillDot} aria-hidden="true" />
              {provider}
            </span>
          ))}
        </div>
      </div>
    </section>
  );
}
