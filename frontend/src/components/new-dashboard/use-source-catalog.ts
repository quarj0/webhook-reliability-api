'use client';

import { useEffect, useState } from 'react';
import { parsePublicSourceCatalog } from '@/lib/public-source-catalog';
import { groupPublicSources, NATIVE_SOURCE_GROUPS, type SourceGroups } from './native-source-catalog';

export function useSourceCatalog(active: boolean) {
  const [groups, setGroups] = useState<SourceGroups | null>(null);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();

    async function load() {
      try {
        const response = await fetch('/api/public-source-catalog', {
          signal: controller.signal,
          cache: 'no-store',
          credentials: 'omit',
        });
        const sources = response.ok ? parsePublicSourceCatalog(await response.json()) : null;
        if (!controller.signal.aborted) setGroups(sources ? groupPublicSources(sources) : null);
      } catch {
        if (!controller.signal.aborted) setGroups(null);
      }
    }
    void load();
    return () => controller.abort();
  }, [active]);

  return { groups: groups ?? NATIVE_SOURCE_GROUPS, usingFallback: groups === null };
}
