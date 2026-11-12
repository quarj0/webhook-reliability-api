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
      description: "Signed webhook delivery with automatic retries, delivery logs and replay. API, CLI and dashboard access on every plan.",
      offers: {
        "@type": "Offer",
        name: "Free",
        price: "0",
        priceCurrency: "GHS",
        description: "1,000 accepted events each calendar month.",
        url: "https://hookstride.com/#pricing",
      },
      featureList: ["HMAC-signed webhook delivery", "Automatic retries", "Idempotent ingestion", "Delivery logs", "Manual replay", "API, CLI and dashboard"],
    },
  ],
};

export function ProductStructuredData() {
  return <script type="application/ld+json" dangerouslySetInnerHTML={{
    __html: JSON.stringify(product).replace(/</g, "\\u003c"),
  }} />;
}
