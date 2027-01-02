import { fetchPublicBillingCatalog } from "@/lib/backend";
import { DEV_PRICING_HOST, parsePublicBillingCatalog, parseUsdCatalog } from "@/lib/public-billing-catalog";

const headers = { "Cache-Control": "no-store", "Content-Type": "application/json" };

export async function GET(request: Request) {
  try {
    const upstream = await fetchPublicBillingCatalog();
    // Only the catalog itself is acceptable. A manual redirect is neither
    // followed nor returned, even if its body could pass schema validation.
    if (upstream.status !== 200) return unavailable("upstream_status");
    const contentType = upstream.headers.get("content-type")?.split(";")[0]?.trim().toLowerCase();
    if (contentType !== "application/json") return unavailable("upstream_content_type");
    const body = await upstream.json();
    const usd = parseUsdCatalog(body);
    if (usd) return Response.json(usd, { headers });
    const catalog = parsePublicBillingCatalog(body);
    if (!catalog) return unavailable("upstream_schema");
    const devOffer = new URL(request.url).origin === "https://" + DEV_PRICING_HOST;
    return Response.json(devOffer ? { ...catalog, display_basis: "dev-usd-sandbox" } : catalog, { headers });
  } catch {
    return unavailable("upstream_fetch_or_decode");
  }
}

function unavailable(reason: "upstream_status" | "upstream_content_type" | "upstream_schema" | "upstream_fetch_or_decode") {
  console.warn("[hookstride] public billing catalog:", reason);
  return Response.json({ detail: "Public pricing is unavailable." }, { status: 503, headers });
}
