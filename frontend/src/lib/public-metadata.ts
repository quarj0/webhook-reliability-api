import type { Metadata } from "next";

export const siteDescription =
  "Hookstride is webhook infrastructure for receiving, verifying and routing inbound webhooks and sending signed outbound webhooks with retries, replay and delivery history.";
const publicSiteOrigin =
  process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN || "https://hookstride.com";

export const socialImage = {
  url: new URL("/images/hookstride-social-v2.png", publicSiteOrigin).toString(),
  width: 1200,
  height: 630,
  alt: "Hookstride: receive, route and send webhooks",
};

// Each public page shares branding while keeping its own preview and URL.
export function publicMetadata(
  title: string,
  description: string,
  path: string,
): Metadata {
  const previewTitle = title.includes("Hookstride")
    ? title
    : title + " — Hookstride";
  return {
    title,
    description,
    alternates: { canonical: path },
    openGraph: {
      type: "website",
      siteName: "Hookstride",
      title: previewTitle,
      description,
      url: "https://hookstride.com" + (path === "/" ? "" : path),
      images: [socialImage],
    },
    twitter: {
      card: "summary_large_image",
      title: previewTitle,
      description,
      images: [socialImage],
    },
  };
}
