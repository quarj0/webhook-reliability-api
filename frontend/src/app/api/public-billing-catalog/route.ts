import { fetchPublicBillingCatalog } from "@/lib/backend";
import { parsePublicBillingCatalog } from "@/lib/public-billing-catalog";

const headers = { "Cache-Control": "no-store", "Content-Type": "application/json" };

export async function GET() {
  try {
    const upstream = await fetchPublicBillingCatalog();
    const catalog = upstream.ok ? parsePublicBillingCatalog(await upstream.json()) : null;
    if (catalog) return Response.json(catalog, { headers });
  } catch {
    // No internal response, provider metadata or configuration is returned.
  }
  return Response.json({ detail: "Public pricing is unavailable." }, { status: 503, headers });
}
