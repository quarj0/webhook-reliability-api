import type { Metadata } from "next";

export const siteDescription =
  "Hookstride is a webhook delivery platform with signed requests, automatic retries, delivery logs, and manual replay where supported. Send app events or route incoming webhooks.";
export const socialImage = {
  url: "/images/hookstride-social.png",
  width: 1200,
  height: 630,
  alt: "Hookstride webhook delivery platform",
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
    // Use the same complete title even when the renderer does not apply a layout template.
    title: { absolute: previewTitle },
    description,
    alternates: { canonical: path },
    openGraph: {
      type: "website",
      siteName: "Hookstride",
      title: previewTitle,
      description,
      url: new URL(path, "https://hookstride.com").toString(),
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
