import type { Metadata } from "next";
import { publicMetadata, siteDescription } from "@/lib/public-metadata";
import { ProductStructuredData } from "@/components/product-structured-data";
import HookstrideHomePage from "@/components/public-home-redesign";
export const metadata: Metadata = publicMetadata(
  "Webhook Delivery Platform",
  siteDescription,
  "/",
);
export default function HomePage() {
  return (
    <>
      <ProductStructuredData />
      <HookstrideHomePage />
    </>
  );
}
