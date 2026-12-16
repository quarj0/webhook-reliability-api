import type { IncomingSource } from "@/lib/console-entities";

export function sourceRouteMode(source: IncomingSource | undefined): "shopify" | "event" | "conditional" | "unavailable" {
  if (!source || source.routing !== "rules") return "unavailable";
  if (source.provider === "shopify") return "shopify";
  if (source.runtime === "go") return "event";
  if (source.runtime === undefined && ["custom", "stripe", "github", "paystack"].includes(source.provider)) return "conditional";
  return "unavailable";
}

export function advancedRouteAvailable(source: IncomingSource | undefined): boolean {
  return source?.advanced_conditions === true && sourceRouteMode(source) !== "unavailable";
}

export function routeFields(source: IncomingSource | undefined, pattern: string, path: string, value: string) {
  const mode = sourceRouteMode(source);
  if (mode === "unavailable" || !pattern || pattern.length > 160) return null;
  if (mode === "shopify" && pattern !== "*" && pattern !== "shopify.event") return null;
  if (mode !== "conditional") return { event_pattern: pattern, match_path: "", match_value: "" };
  if (Boolean(path) !== Boolean(value) || path.length > 160 || value.length > 255) return null;
  return { event_pattern: pattern, match_path: path, match_value: value };
}

export type RouteConditions = { mode: "all" | "any"; rules: ({ path: string; op: "exists" } | { path: string; op: "eq"; value: string | number | boolean | null })[] };

export function parseRouteConditions(raw: string): RouteConditions | null {
  try {
    if (raw.length > 4096) return null;
    const data = JSON.parse(raw);
    if (!data || typeof data !== "object" || Object.keys(data).length !== 2 ||
        !["all", "any"].includes(data.mode) || !Array.isArray(data.rules) ||
        data.rules.length < 1 || data.rules.length > 5) return null;
    const keys = new Set<string>();
    for (const rule of data.rules) {
      if (!rule || typeof rule !== "object" || typeof rule.path !== "string" ||
          rule.path.length > 160 || !/^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$/.test(rule.path) ||
          rule.path.split(".").length > 8 || rule.path.split(".").some((p: string) => ["__proto__", "constructor", "prototype"].includes(p))) return null;
      if (rule.op === "exists") {
        if (Object.keys(rule).length !== 2) return null;
      } else if (rule.op === "eq") {
        const value = rule.value;
        if (Object.keys(rule).length !== 3 || !(value === null || typeof value === "boolean" ||
            (typeof value === "string" && value.length <= 255) ||
            (typeof value === "number" && Number.isFinite(value) && Math.abs(value) <= Number.MAX_SAFE_INTEGER))) return null;
      } else return null;
      const key = JSON.stringify([rule.path, rule.op, rule.value]);
      if (keys.has(key)) return null;
      keys.add(key);
    }
    return data as RouteConditions;
  } catch { return null; }
}

export function routeConditionsMatch(expected: RouteConditions, actual: unknown): boolean {
  let parsed: RouteConditions | null;
  try { parsed = parseRouteConditions(JSON.stringify(actual)); } catch { return false; }
  if (!parsed || parsed.mode !== expected.mode || parsed.rules.length !== expected.rules.length) return false;
  const keys = (rules: RouteConditions["rules"]) => rules.map(rule =>
    JSON.stringify([rule.path, rule.op, rule.op === "eq" ? rule.value : null])).sort();
  const a = keys(expected.rules), b = keys(parsed.rules);
  return a.every((key, index) => key === b[index]);
}


export function canonicalGoIngressOrigin(origin?: string): string {
  return origin?.replace(/\\/+$/, "").replace(/\\/go$/, "") ?? "";
}

export function goIngressUrl(origin: string | undefined, sourceId: string | undefined): string {
  const base = canonicalGoIngressOrigin(origin);
  return base && sourceId ? `${base}/ingest/v2/${sourceId}/` : "";
}

export function referenceRoutingAvailable(provider: string, goOriginAvailable: boolean, goCustomEnabled: boolean): boolean {
  if (provider === "shopify") return false;
  if (provider === "custom") return !(goCustomEnabled || goOriginAvailable);
  if (["stripe", "github", "paystack"].includes(provider) && goOriginAvailable) return false;
  return true;
}

export function effectiveIncomingRouting(provider: string, requestedRouting: string, goOriginAvailable: boolean, goCustomEnabled: boolean): string {
  return referenceRoutingAvailable(provider, goOriginAvailable, goCustomEnabled) ? requestedRouting : "rules";
}
