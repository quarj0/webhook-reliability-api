import type { IncomingRoute, IncomingSource } from "@/lib/console-entities";

export const incomingProviders = [
  { id: "custom", label: "Custom", detail: "Verify events from your own application." },
  { id: "stripe", label: "Stripe", detail: "Receive payment and subscription events." },
  { id: "github", label: "GitHub", detail: "Receive repository events." },
  { id: "paystack", label: "Paystack", detail: "Receive payment and transfer events." },
  { id: "shopify", label: "Shopify", detail: "Receive Shopify store events." },
] as const;
export type WizardProvider = (typeof incomingProviders)[number]["id"];

const record = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);
const uuid = (value: unknown): value is string =>
  typeof value === "string" && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(value);

export function safeIngestOrigin(value: unknown, allowConfiguredPort = false): string | undefined {
  if (typeof value !== "string" || !value) return;
  try {
    const url = new URL(value);
    if (url.protocol === "https:" && url.hostname && !url.username &&
      !url.password && (!url.port || allowConfiguredPort) && !url.search && !url.hash &&
      ["/", "/go", "/go/"].includes(url.pathname)) {
      return url.origin + (url.pathname.startsWith("/go") ? "/go" : "");
    }
  } catch { /* No public address is known. */ }
}

// Proxy/timeouts can be observed after a commit. Only explicit rejections of
// this existing API contract should unlock the same submit action.
export function knownCreationRejection(status: number): boolean {
  return [400, 401, 403, 404, 422].includes(status);
}

export function readWizardSource(raw: unknown, provider: WizardProvider, destinationId: string):
  { source: IncomingSource; route?: IncomingRoute; sourceSecret: string } | undefined {
  if (!record(raw) || !uuid(raw.id) || raw.provider !== provider ||
    raw.routing !== "rules" || typeof raw.is_active !== "boolean" ||
    typeof raw.name !== "string" || typeof raw.created_at !== "string") return;
  const source: IncomingSource = {
    id: raw.id,
    name: raw.name,
    provider,
    routing: "rules",
    reference_path: "",
    is_active: raw.is_active,
    created_at: raw.created_at,
    ingest_origin: safeIngestOrigin(raw.ingest_origin),
    runtime: raw.runtime === "go" ? "go" : undefined,
  };
  const route = raw.default_route;
  const confirmed = record(route) && uuid(route.id) && route.source === source.id &&
    route.endpoint === destinationId && route.event_pattern === "*" &&
    route.match_path === "" && route.match_value === "" && route.is_active === true;
  const sourceSecret = provider === "custom" && typeof raw.signing_secret === "string" ? raw.signing_secret : "";
  return {
    source,
    route: confirmed ? {
      id: route.id as string, source: source.id, endpoint: destinationId,
      event_pattern: "*", match_path: "", match_value: "", is_active: true,
    } : undefined,
    sourceSecret,
  };
}
