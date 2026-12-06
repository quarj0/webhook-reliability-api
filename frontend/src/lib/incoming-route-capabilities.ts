import type { IncomingRoute, IncomingSource } from "@/lib/console-entities";

export function advancedRouteAvailable(source: IncomingSource | undefined): boolean {
  return source?.routing === "rules" && source.runtime !== "go" &&
    source.provider !== "shopify" && source.advanced_conditions === true;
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

export function routeSubmission(
  base: { source: string; endpoint: string; event_pattern: string },
  conditionText: string | null,
  matchPath: string,
  matchValue: string,
) {
  if (conditionText === null) {
    return { path: "routes", payload: { ...base, match_path: matchPath, match_value: matchValue } };
  }
  const conditions = parseRouteConditions(conditionText);
  return conditions ? { path: "condition-routes", payload: { ...base, conditions } } : null;
}

export function canEditRouteConditions(
  canManage: boolean,
  source: IncomingSource | undefined,
  route: IncomingRoute,
): boolean {
  if (!canManage || !advancedRouteAvailable(source) ||
      source?.edit_advanced_conditions !== true || source.id !== route.source ||
      route.is_active !== true) return false;
  try { return parseRouteConditions(JSON.stringify(route.conditions)) !== null; }
  catch { return false; }
}

export function editRouteSubmission(
  canManage: boolean,
  source: IncomingSource | undefined,
  route: IncomingRoute,
  raw: string,
) {
  if (!canEditRouteConditions(canManage, source, route)) return null;
  const conditions = parseRouteConditions(raw);
  return conditions ? { path: "condition-routes/" + encodeURIComponent(route.id), conditions } : null;
}
