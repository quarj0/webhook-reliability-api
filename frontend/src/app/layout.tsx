import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import "./globals.css";
import "./support.css";
import "./support-admin.css";
import { ToastProvider } from "@/components/toast-provider";
import { SupportWidget } from "@/components/support-widget";

// Keep both Next.js and Vinext/Cloudflare responsive on real mobile browsers.
export const viewport: Viewport = { width: "device-width", initialScale: 1 };

export const metadata: Metadata = {
  title: { default: "Hookstride", template: "%s — Hookstride" },
  description: "Dependable webhook delivery, retries, and observability.",
  icons: {
    icon: [{ url: "/mark.svg", type: "image/svg+xml", sizes: "any" }],
    shortcut: "/mark.svg",
    apple: "/mark.svg",
  },
};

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
      <body><ToastProvider />{children}<SupportWidget /></body>
    </html>
  );
}
