import type { SourceGroups } from './native-source-catalog';

const DEMO_ONLY_PROVIDERS = ['Medusa', 'GitBucket'] as const;

export function buildPreviewProviders(sourceGroups: SourceGroups) {
  const verificationByName = new Map<string, string>();
  const groups = sourceGroups.map(({ label, providers }) => ({
    label,
    providers: providers.flatMap(([, name, verification]) => {
      if (verificationByName.has(name)) return [];
      verificationByName.set(name, verification);
      return [name];
    }),
  })).filter(group => group.providers.length > 0);

  const demoOnly = DEMO_ONLY_PROVIDERS.filter(name => !verificationByName.has(name));
  if (demoOnly.length) groups.push({ label: 'Additional simulations', providers: demoOnly });

  return {
    groups,
    names: groups.flatMap(group => group.providers),
    verification: (provider: string, fallback = 'Simulated verification') => verificationByName.get(provider) ?? fallback,
  };
}
