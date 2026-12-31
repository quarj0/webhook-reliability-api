import type { Metadata } from "next";

export const siteDescription =
  "Send signed webhooks with automatic retries, replay and delivery history. Focus on building your product, not managing delivery infrastructure.";
export const socialImage = {
  url: "https://hookstride.com/images/hookstride-social-v2.png",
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
