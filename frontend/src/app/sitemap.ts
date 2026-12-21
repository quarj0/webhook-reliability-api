import type { MetadataRoute } from "next";
import { acquisitionPaths } from "@/lib/acquisition";
import { competitorComparisons } from "@/lib/competitor-comparisons";

const siteOrigin = (
  process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN || "https://hookstride.com"
).replace(/\/+$/, "");

const LAST_MODIFIED = new Date("2026-12-21T00:00:00.000Z");

const publicPaths = [
  "/",
  "/compare",
  "/security",
  "/tools",
  "/use-cases",
  "/guides/at-least-once-delivery-and-idempotency",
  "/docs",
  "/docs/reference",
  "/docs/performance",
  "/how-it-works",
  "/support",
  "/integrations",
  "/terms",
  "/privacy",
  "/acceptable-use",
  "/billing-policy",
  "/cookies",
  "/data-processing",
  "/security-policy",
  "/subprocessors",
  ...acquisitionPaths,
  ...competitorComparisons.map(({ slug }) => "/compare/" + slug),
];

function priorityFor(path: string): number {
  if (path === "/") return 1.0;
  if (
    path === "/docs" ||
    path === "/docs/reference" ||
    path === "/how-it-works"
  ) {
    return 0.9;
  }
  if (
    path === "/compare" ||
    path === "/integrations" ||
    path === "/docs/performance"
  ) {
    return 0.8;
  }
  if (path.startsWith("/compare/")) return 0.7;
  if (path.startsWith("/guides/")) return 0.7;
  if (path === "/support") return 0.6;
  return 0.5;
}

function changeFrequencyFor(
  path: string,
): MetadataRoute.Sitemap[number]["changeFrequency"] {
  if (path === "/" || path === "/docs/performance") return "weekly";
  if (
    path === "/docs" ||
    path === "/docs/reference" ||
    path === "/integrations" ||
    path.startsWith("/compare")
  ) {
    return "weekly";
  }
  return "monthly";
}

export default function sitemap(): MetadataRoute.Sitemap {
  return [...new Set(publicPaths)].map((path) => {
    const normalizedPath = path.startsWith("/") ? path : `/${path}`;
    return {
      url: new URL(normalizedPath, `${siteOrigin}/`).toString(),
      lastModified: LAST_MODIFIED,
      changeFrequency: changeFrequencyFor(normalizedPath),
      priority: priorityFor(normalizedPath),
    };
  });
}
