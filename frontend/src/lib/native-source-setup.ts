// The public catalog is not a provisioning allowlist. Only these known
// contracts may be enabled by authenticated, project-scoped inventory.
export const MANAGED_SOURCE_OPTIONS = [
  ["checkout", "Checkout.com"],
  ["sumsub", "Sumsub"],
  ["standard_webhooks", "Standard Webhooks"],
  ["gitbucket", "GitBucket"],
  ["medusa_cloud", "Medusa Cloud"],
] as const;

export function isManagedSourceProvider(slug: unknown): boolean {
  return MANAGED_SOURCE_OPTIONS.some(([id]) => id === slug);
}

export function managedSourceSetup(value: unknown): string[] {
  if (!Array.isArray(value) || !value.every(slug => typeof slug === "string")) return [];
  return MANAGED_SOURCE_OPTIONS.filter(([id]) => value.includes(id)).map(([id]) => id);
}
