import type { MetadataRoute } from "next";
import { acquisitionPaths } from "@/lib/acquisition";

const siteOrigin = "https://hookstride.com";
const publicPaths = [
  "/",
  "/compare",
  "/compare/hookdeck",
  "/compare/svix",
  "/docs",
  "/docs/cli",
  "/changelog",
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
  ...acquisitionPaths.filter((path) => !["/compare", "/compare/hookdeck", "/compare/svix"].includes(path)),
];

export default function sitemap(): MetadataRoute.Sitemap {
  return publicPaths.map((path) => ({
    url: new URL(path, siteOrigin).toString(),
  }));
}
