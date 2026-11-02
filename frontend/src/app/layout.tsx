import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "Hookstride", template: "%s — Hookstride" },
  description: "Dependable webhook delivery, retries, and observability.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return <html lang="en">
    <head>
      {/* A static fallback for Vite/Cloudflare RSC CSS delivery; generated from the
          same Django styles as globals.css, and harmless under the Next.js dev server. */}
      <link rel="stylesheet" href="/styles/hookstride-django.css" />
    </head>
    <body>{children}</body>
  </html>;
}
