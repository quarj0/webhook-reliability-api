import type { Metadata, Viewport } from "next";
import Script from "next/script";
import type { ReactNode } from "react";
import "./globals.css";
import "./support.css";
import "./support-admin.css";
import { ToastProvider } from "@/components/toast-provider";
import { HookstrideSupportWidget } from "@/components/support-widget";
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
      title: "Hookstride — Reliable Webhook Infrastructure",
      description: siteDescription,
      url: "https://hookstride.com",
      images: [socialImage],
    },
    twitter: {
      card: "summary_large_image",
      title: "Hookstride — Reliable Webhook Infrastructure",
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
    <html lang="en" suppressHydrationWarning>
      <head>
        <meta name="viewport" content="width=device-width,initial-scale=1" />
        <script
          dangerouslySetInnerHTML={{
            __html: `(() => { const media = window.matchMedia('(prefers-color-scheme: dark)'); const apply = () => { const theme = media.matches ? 'dark' : 'light'; document.documentElement.dataset.theme = theme; document.documentElement.style.colorScheme = theme; }; apply(); media.addEventListener?.('change', apply); })();`,
          }}
        />
        <link rel="icon" type="image/svg+xml" href="/mark.svg" sizes="any" />
        <link rel="shortcut icon" href="/mark.svg" type="image/svg+xml" />
      </head>
      <body>
        <Script src="/js/hookstride-interactions.js" strategy="afterInteractive" />
        <ToastProvider />
        {children}
        <HookstrideSupportWidget />
      </body>
    </html>
  );
}
