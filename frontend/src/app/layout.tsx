import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";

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
        {/* A static fallback for Vite/Cloudflare RSC CSS delivery; generated from the
          same Django styles as globals.css, and harmless under the Next.js dev server. */}
        <link rel="stylesheet" href="/styles/hookstride-django.css" />
        <link rel="icon" type="image/svg+xml" href="/mark.svg" sizes="any" />
        <link rel="shortcut icon" href="/mark.svg" type="image/svg+xml" />
        <script src="/js/hookstride-interactions.js" defer />
      </head>
      <body>{children}</body>
    </html>
  );
}
