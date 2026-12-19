import { NATIVE_SOURCE_GROUPS } from './native-source-catalog';

// Keep provider values stable for saved Testing sources and events.
const DEMO_ONLY_PROVIDERS = ['Medusa', 'GitBucket'] as const;

export const PREVIEW_PROVIDER_GROUPS: readonly {label: string; providers: readonly string[]}[] = [
  ...NATIVE_SOURCE_GROUPS.map(({ label, providers }) => ({
    label,
    providers: providers.map(([, name]) => name),
  })),
  { label: 'Additional simulations', providers: DEMO_ONLY_PROVIDERS },
];
export const PREVIEW_PROVIDERS = PREVIEW_PROVIDER_GROUPS.flatMap(({ providers }) => [...providers]);

const verificationByName = new Map<string, string>(
  NATIVE_SOURCE_GROUPS.flatMap(({ providers }) => providers.map(([, name, verification]) => [name, verification] as const)),
);

export function previewVerification(provider: string): string {
  return verificationByName.get(provider) ?? 'Simulated verification';
}
