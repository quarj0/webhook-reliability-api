import type { MetadataRoute } from "next";
import { bundledPublicProviders } from "@/lib/provider-directory";
import { fixedIntegrationSlugs } from "@/lib/public-integration-details";
import { acquisitionPaths } from "@/lib/acquisition";

const siteOrigin = "https://hookstride.com";
const publicPaths = [
  "/",
  "/compare",
  "/compare/hookdeck",
  "/compare/svix",
  "/pricing",
  "/changelog",
  "/docs/cli",
  "/docs/sdks",
  "/docs",
  "/docs/reference",
  "/docs/performance",
  "/how-it-works",
  "/support",
  "/integrations",
  ...bundledPublicProviders.map(source => "/integrations/"+source.slug),
  ...fixedIntegrationSlugs.map(slug => "/integrations/"+slug),
  "/terms",
  "/privacy",
  "/acceptable-use",
  "/billing-policy",
  "/cookies",
  "/data-processing",
  "/security-policy",
  "/subprocessors",
  ...acquisitionPaths.filter((path) => !["/compare", "/compare/hookdeck", "/compare/svix"].includes(path)),
];

export default function sitemap(): MetadataRoute.Sitemap {
  return [...new Set(publicPaths)].map((path) => ({
    url: new URL(path, siteOrigin).toString(),
  }));
}
