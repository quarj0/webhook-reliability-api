'use client';

import { useEffect, useRef, useState } from 'react';
import { parsePublicSourceCatalog } from '@/lib/public-source-catalog';
import { groupPublicSources, NATIVE_SOURCE_GROUPS, type SourceGroups } from './native-source-catalog';

export function useSourceCatalog(active: boolean) {
  const [groups, setGroups] = useState<SourceGroups | null>(null);
  const nextRead = useRef(0);
  useEffect(() => {
    if (!active || Date.now() < nextRead.current) return;
    const controller = new AbortController();

    async function load() {
      try {
        const response = await fetch('/api/public-source-catalog', {
          signal: controller.signal,
          cache: 'no-store',
          credentials: 'omit',
        });
        const sources = response.ok ? parsePublicSourceCatalog(await response.json()) : null;
        if (sources && !controller.signal.aborted) {
          nextRead.current = Date.now() + 300_000;
          setGroups(groupPublicSources(sources));
        }
      } catch {
        // Keep the last public catalog or the bundled fallback.
      }
    }
    void load();
    return () => controller.abort();
  }, [active]);

  return { groups: groups ?? NATIVE_SOURCE_GROUPS, usingFallback: groups === null };
}
