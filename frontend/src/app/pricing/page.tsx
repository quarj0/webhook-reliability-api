import { publicMetadata } from "@/lib/public-metadata";
import { CatalogCards } from "@/components/catalog-cards";
import { PublicShell } from "@/components/public-shell";

export const metadata = publicMetadata("Webhook pricing", "Current Free, Flex and Team allowances and prices.", "/pricing");

export default function PricingPage() {
  return <PublicShell>
    <main id="main" className="mx-auto max-w-6xl space-y-8 px-6 py-16">
      <h1 className="text-4xl font-bold">Webhook pricing</h1>
      <CatalogCards full />
    </main>
  </PublicShell>;
}
