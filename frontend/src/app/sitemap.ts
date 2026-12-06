import type { MetadataRoute } from "next";

const siteOrigin = "https://hookstride.com";
const publicPaths = [
  "/",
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
];

export default function sitemap(): MetadataRoute.Sitemap {
  return publicPaths.map((path) => ({
    url: new URL(path, siteOrigin).toString(),
  }));
}
