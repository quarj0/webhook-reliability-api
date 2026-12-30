import { Webhook } from "lucide-react";
import { providerBrand, canonicalProviderSlug } from "@/lib/provider-directory";

export function ProviderLogo({ slug, name, size = "regular" }: { slug: string; name: string; size?: "regular" | "large" }) {
  const brand = providerBrand(canonicalProviderSlug(slug));
  const isCustom = slug === "custom" || slug === "custom-hmac";
  const box = size === "large" ? "h-16 w-16" : "h-11 w-11";
  const icon = size === "large" ? "h-10 w-10" : "h-8 w-8";
  // Locally pinned provider assets only. Brand images are decorative next to
  // the actual provider name; a text fallback is not an invented brand mark.
  return (
    <span className={`flex ${box} shrink-0 items-center justify-center overflow-hidden rounded-xl border ${brand?.file ? "border-[#dadada] bg-white" : "border-zinc-800 bg-[#09090b]"}`} data-provider-logo={brand?.file ? "brand" : isCustom ? "custom" : "unbranded"} aria-hidden="true">
      {brand?.file ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={`/provider-logos/${brand.file}`} alt="" className={`${icon} object-contain`} loading="lazy" width={40} height={40} />
      ) : isCustom ? (
        <Webhook className={`${icon} text-orange-400`} />
      ) : (
        <span className="font-semibold text-zinc-300">{name.trim().split(/\s+/).slice(0, 2).map(word => word[0]).join("").slice(0, 2).toUpperCase()}</span>
      )}
    </span>
  );
}
