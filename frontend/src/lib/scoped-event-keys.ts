// Capability and exact one-time credential receipt validation for the existing dashboard.
// V1 includes the commissioned event/read/write/replay/metrics subset.
// V2 adds resource permissions; availability always comes from the backend.
const legacySupported = new Set(["events:read", "events:write", "events:replay", "metrics:read"]);
const supported = new Set([
  ...legacySupported,
  "destinations:read", "destinations:write", "sources:read", "sources:write",
  "routes:read", "routes:write", "alerts:read", "alerts:write", "usage:read",
]);
type Dict = Record<string, unknown>;
const object = (value: unknown): value is Dict =>
  !!value && typeof value === "object" && !Array.isArray(value);

export function requestedEventScopes(value: unknown): string[] | null {
  if (!Array.isArray(value) || !value.length || value.length > supported.size ||
      !value.every(scope => typeof scope === "string" && supported.has(scope)) ||
      new Set(value).size !== value.length) return null;
  return [...value].sort();
}

export function availableEventScopes(catalog: unknown): string[] {
  if (!object(catalog) || (catalog.version !== 1 && catalog.version !== 2) ||
      catalog.scoped_issuance_available !== true || !Array.isArray(catalog.scopes)) return [];
  const known = catalog.version === 1 ? legacySupported : supported;
  const ids: string[] = [];
  for (const scope of catalog.scopes) {
    if (!object(scope) || typeof scope.id !== "string" || ids.includes(scope.id)) return [];
    ids.push(scope.id);
  }
  return catalog.scopes.filter(scope =>
    object(scope) && typeof scope.id === "string" && known.has(scope.id) &&
    scope.available === true,
  ).map(scope => (scope as Dict).id as string).sort();
}

export function scopeCatalogMetadata(catalog: unknown) {
  if (!object(catalog) || !Array.isArray(catalog.scopes)) return null;
  const available = availableEventScopes(catalog);
  return {
    version: catalog.version === 1 || catalog.version === 2 ? catalog.version : null,
    scoped_issuance_available: available.length > 0,
    scopes: catalog.scopes.filter(scope => object(scope) && typeof scope.id === "string").map(scope => ({
      id: scope.id,
      title: typeof scope.title === "string" ? scope.title : undefined,
      description: typeof scope.description === "string" ? scope.description : "",
      group: typeof scope.group === "string" ? scope.group : undefined,
      available: available.includes(scope.id as string),
    })),
  };
}

export function allowedEventScopes(scopes: string[], catalog: unknown): boolean {
  const exact = requestedEventScopes(scopes);
  const available = availableEventScopes(catalog);
  return exact !== null && exact.every(scope => available.includes(scope));
}

export function issuedKeyMatches(expected: string[] | null, actual: unknown, key: unknown): boolean {
  if (typeof key !== "string") return false;
  if (expected === null)
    return actual === null && /^whrk_[a-f0-9]{16}_[A-Za-z0-9_-]{43}$/.test(key);
  const normalized = requestedEventScopes(actual);
  return normalized !== null && expected.length === normalized.length &&
    expected.every((value, index) => value === normalized[index]) &&
    /^whrks_[a-f0-9]{16}_[A-Za-z0-9_-]{43}$/.test(key);
}

export const projectDeliveryKey = /^whrks?_[a-f0-9]{16}_[A-Za-z0-9_-]{43}$/;
