import type { Metadata } from "next";

export const siteDescription =
  "Signed webhook delivery with automatic retries, searchable delivery logs and replay. Start free, then choose prepaid event usage with no automatic renewal.";

export const socialImage = {
  url: "/images/hookstride-social.png",
  width: 1200,
  height: 630,
  alt: "Hookstride — Signed webhook delivery with retries, logs and replay",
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
