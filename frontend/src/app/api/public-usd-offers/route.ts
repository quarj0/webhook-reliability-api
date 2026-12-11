import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { parsePublicUsdOffers } from "@/lib/public-usd-offers";

const headers = { "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" };
const json = (data: unknown, status: number) => Response.json(data, { status, headers });

export async function GET(request: Request) {
  // The production homepage must never inherit an advertised sandbox rate.
  if (new URL(request.url).origin !== "https://hookstride.com") return json(null, 404);
  const result = await boundedBackendRead(signal => fetch(
    "https://api.hookstride.com/api/v1/billing/usd-offers/", {
      signal, cache: "no-store", redirect: "manual", headers: { Accept: "application/json" },
    },
  ), async response => {
    if (response.status !== 200 ||
        response.headers.get("content-type")?.split(";")[0].trim() !== "application/json") return null;
    const raw = await response.text();
    return raw.length <= 4096 ? parsePublicUsdOffers(JSON.parse(raw)) : null;
  }, 2500);
  // A not-yet-present or explicitly inactive USD route keeps the current
  // legacy presentation. An outage does not attest which offer is active.
  if (result?.status === 404) return json(null, 404);
  return result?.status === 200 && result.data ? json(result.data, 200) : json(null, 503);
}
