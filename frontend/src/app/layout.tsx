import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import "./globals.css";
import "./support.css";
import "./support-admin.css";
import { ToastProvider } from "@/components/toast-provider";
import { SupportWidget } from "@/components/support-widget";
import { siteDescription, socialImage } from "@/lib/public-metadata";

// Keep both Next.js and Vinext/Cloudflare responsive on real mobile browsers.
export const viewport: Viewport = { width: "device-width", initialScale: 1 };

export function generateMetadata(): Metadata {
  const isProductionSite =
    (process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN || "https://hookstride.com") ===
    "https://hookstride.com";

  return {
    title: { default: "Hookstride", template: "%s — Hookstride" },
    metadataBase: new URL("https://hookstride.com"),
    description: siteDescription,
    robots: isProductionSite
      ? { index: true, follow: true }
      : { index: false, follow: false },
    openGraph: {
      type: "website",
      siteName: "Hookstride",
      title: "Hookstride — Reliable Webhook Delivery",
      description: siteDescription,
      url: "https://hookstride.com",
      images: [socialImage],
    },
    twitter: {
      card: "summary_large_image",
      title: "Hookstride — Reliable Webhook Delivery",
      description: siteDescription,
      images: [socialImage],
    },
    icons: {
      icon: [{ url: "/mark.svg", type: "image/svg+xml", sizes: "any" }],
      shortcut: "/mark.svg",
      apple: "/mark.svg",
    },
  };
}

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" data-theme="light" suppressHydrationWarning>
      <head>
        <meta name="viewport" content="width=device-width,initial-scale=1" />
        {/* A static fallback for Vite/Cloudflare RSC CSS delivery; generated from the
          same Django styles as globals.css, and harmless under the Next.js dev server. */}
        <link rel="stylesheet" href="/styles/hookstride-django.css" />
        <link rel="icon" type="image/svg+xml" href="/mark.svg" sizes="any" />
        <link rel="shortcut icon" href="/mark.svg" type="image/svg+xml" />
        <script src="/js/hookstride-interactions.js" defer />
      </head>
      <body>
        <ToastProvider />
        {children}
        <SupportWidget />
      </body>
    </html>
  );
}
