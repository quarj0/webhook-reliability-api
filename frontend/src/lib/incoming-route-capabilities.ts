import type { IncomingSource } from "@/lib/console-entities";

export function sourceRouteMode(source: IncomingSource | undefined): "shopify" | "event" | "conditional" | "unavailable" {
  if (!source || source.routing !== "rules") return "unavailable";
  if (source.provider === "shopify") return "shopify";
  if (source.runtime === "go") return "event";
  if (source.runtime === undefined && ["custom", "stripe", "github", "paystack"].includes(source.provider)) return "conditional";
  return "unavailable";
}

export function routeFields(source: IncomingSource | undefined, pattern: string, path: string, value: string) {
  const mode = sourceRouteMode(source);
  if (mode === "unavailable" || !pattern || pattern.length > 160) return null;
  if (mode === "shopify" && pattern !== "*" && pattern !== "shopify.event") return null;
  if (mode !== "conditional") return { event_pattern: pattern, match_path: "", match_value: "" };
  if (Boolean(path) !== Boolean(value) || path.length > 160 || value.length > 255) return null;
  return { event_pattern: pattern, match_path: path, match_value: value };
}
