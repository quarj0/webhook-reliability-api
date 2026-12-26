import type { MetadataRoute } from "next";
import { fixedIntegrationSlugs } from "@/lib/public-integration-details";
import { bundledPublicProviders } from "@/lib/provider-directory";
import { acquisitionPaths } from "@/lib/acquisition";
import { competitorComparisons } from "@/lib/competitor-comparisons";

const siteOrigin = "https://hookstride.com";
const publicPaths = [
  "/",
  "/pricing",
  "/docs",
  "/docs/reference",
  "/docs/cli",
  "/docs/sdks",
  "/docs/performance",
  "/how-it-works",
  "/support",
  "/changelog",
  "/integrations",
  ...bundledPublicProviders.map(source => "/integrations/" + source.slug),
  ...fixedIntegrationSlugs.map(slug => "/integrations/" + slug),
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

export default function sitemap(): MetadataRoute.Sitemap {
  return [...new Set(publicPaths)].map((path) => ({
    url: new URL(path, siteOrigin).toString(),
  }));
}
