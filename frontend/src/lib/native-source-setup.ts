import { NATIVE_SOURCE_GROUPS } from '@/components/new-dashboard/native-source-catalog';

// Inventory must confirm live support before provisioning.
export const MANAGED_SOURCE_OPTIONS: readonly (readonly [string,string])[] =
  NATIVE_SOURCE_GROUPS.flatMap(group => group.providers.map(([slug,name]) => [slug,name] as const))
    .filter(([slug]) => !['custom','shopify','braintree'].includes(slug));

export function isManagedSourceProvider(slug: unknown): boolean {
  return MANAGED_SOURCE_OPTIONS.some(([id]) => id === slug);
}

export function managedSourceSetup(value: unknown): string[] {
  if (!Array.isArray(value) || !value.every(slug => typeof slug === "string")) return [];
  return MANAGED_SOURCE_OPTIONS.filter(([id]) => value.includes(id)).map(([id]) => id).sort();
}
