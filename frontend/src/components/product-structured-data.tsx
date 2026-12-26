import { siteDescription } from "@/lib/public-metadata";

const product = {
  "@context": "https://schema.org",
  "@graph": [
    {
      "@type": "Organization",
      "@id": "https://hookstride.com/#organization",
      name: "Hookstride",
      url: "https://hookstride.com",
      logo: "https://hookstride.com/mark.svg",
    },
    {
      "@type": "WebSite",
      name: "Hookstride",
      url: "https://hookstride.com",
      publisher: { "@id": "https://hookstride.com/#organization" },
    },
    {
      "@type": "SoftwareApplication",
      name: "Hookstride",
      applicationCategory: "DeveloperApplication",
      operatingSystem: "Web",
      url: "https://hookstride.com",
      description: siteDescription,
      offers: {
        "@type": "Offer",
        name: "Free",
        price: "0",
        priceCurrency: "GHS",
        description: "Free plan with a monthly event allowance. Review workspace billing for current allowances and terms.",
        url: "https://hookstride.com/pricing",
      },
      featureList: [
        "HMAC-signed webhook delivery",
        "Incoming signature verification for Stripe, Paystack, GitHub, Shopify (where enabled) and custom HMAC",
        "Event-type routing, exact field matching and trusted references",
        "Multi-destination fan-out",
        "Durable ingestion",
        "Automatic retries",
        "Idempotent ingestion",
        "Delivery logs",
        "Manual replay",
        "API, CLI and dashboard",
      ],
    },
  ],
};

export function ProductStructuredData() {
  return (
    <script
      type="application/ld+json"
      dangerouslySetInnerHTML={{
        __html: JSON.stringify(product).replace(/</g, "\\u003c"),
      }}
    />
  );
}
