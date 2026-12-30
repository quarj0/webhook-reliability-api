import type { SourceGroups } from './native-source-catalog';

// Store event simulation is distinct from the Medusa Cloud platform callbacks.
const STORE_SIMULATION = 'Medusa Store (demo)';
const GITBUCKET = 'GitBucket';

export function buildPreviewProviders(sourceGroups: SourceGroups) {
  const catalogSlugs = new Set(sourceGroups.flatMap(group => group.providers.map(([slug]) => slug)));
  const verificationByName = new Map<string, string>();
  const groups = sourceGroups.map(({ label, providers }) => ({
    label,
    providers: providers.flatMap(([, name, verification]) => {
      if (verificationByName.has(name)) return [];
      verificationByName.set(name, verification);
      return [name];
    }),
  })).filter(group => group.providers.length > 0);

  const demoOnly = [STORE_SIMULATION, ...(catalogSlugs.has('gitbucket') ? [] : [GITBUCKET])]
    .filter(name => !verificationByName.has(name));
  if (demoOnly.length) groups.push({ label: 'Additional simulations', providers: demoOnly });

  return {
    groups,
    names: groups.flatMap(group => group.providers),
    verification: (provider: string, fallback = 'Simulated verification') => verificationByName.get(provider) ?? fallback,
  };
}
