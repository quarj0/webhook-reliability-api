'use client';

import { sourceProviderDisplayName } from './native-source-catalog';
import { useId, useRef, useState } from 'react';
import { BookOpen, X } from 'lucide-react';
import { LIVE_SETUP_SOURCE_SLUGS, type SourceGroups } from './native-source-catalog';

export function SourceCatalogDialog({ groups, usingFallback, availableManaged = [] }: { groups: SourceGroups; usingFallback: boolean; availableManaged?: readonly string[] }) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const trigger = useRef<HTMLButtonElement>(null);
  const close = () => { setOpen(false); trigger.current?.focus(); };
  const titleId = useId();
  const inputId = useId();
  const needle = query.trim().toLocaleLowerCase();
  const visible = groups.map(({label, providers}) => ({
    label,
    providers: providers.filter(row => row.some(value => value.toLocaleLowerCase().includes(needle) || sourceProviderDisplayName(value).toLocaleLowerCase().includes(needle))),
  })).filter(group => group.providers.length);

  return (
    <>
      <button ref={trigger} type="button" onClick={() => {setQuery(''); setOpen(true);}}
        className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs text-zinc-200 hover:bg-zinc-800"
      >
        <BookOpen aria-hidden="true" className="size-3.5" />
        Source Catalog
      </button>
      {open && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
          <section role="dialog" aria-modal="true" aria-labelledby={titleId}
            className="flex max-h-[min(85dvh,36rem)] w-full max-w-lg flex-col gap-3 overflow-hidden rounded-xl border border-zinc-800 bg-[#111113] p-4"
            onKeyDown={event => {if (event.key === 'Escape') close();}}
          >
            <div className="flex items-center justify-between gap-2">
              <h2 id={titleId} className="text-sm font-semibold">Incoming Source Catalog</h2>
              <button type="button" aria-label="Close source catalog" onClick={close} className="p-2 text-zinc-400 hover:text-zinc-100"><X className="size-4" /></button>
            </div>
            <p className="text-xs text-zinc-400">Browse verification methods. Provider listing alone does not enable setup.</p>
            {usingFallback && <p className="text-xs text-zinc-400">Showing the bundled catalog while the live catalog is unavailable.</p>}
            <label htmlFor={inputId} className="sr-only">Search source catalog</label>
            <input id={inputId} autoFocus type="search" value={query} onChange={e => setQuery(e.target.value)}
              placeholder="Search providers or methods…"
              className="w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-xs text-zinc-100"
            />
            <div className="min-h-0 overflow-y-auto overscroll-contain divide-y divide-zinc-800">
              {visible.length === 0 && <p role="status" className="p-3 text-xs text-zinc-400">No matching sources.</p>}
              {visible.map(({label,providers}) => (
                <section key={label} aria-label={label} className="py-2">
                  <h3 className="px-2 text-xs font-medium text-zinc-400">{label}</h3>
                  <ul>
                    {providers.map(([slug,name,method]) => (
                      <li key={slug} className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1 px-2 py-2 text-xs">
                        <div className="min-w-0">
                          <div className="font-medium text-zinc-100">{sourceProviderDisplayName(name)}</div>
                          <div className="wrap-anywhere text-zinc-400">{method}</div>
                        </div>
                        <span className="rounded border border-zinc-700 px-1.5 py-0.5 text-[10px] text-zinc-400">{availableManaged.includes(slug) ? 'Available for this project' : LIVE_SETUP_SOURCE_SLUGS.has(slug) ? 'Project-dependent' : 'Not available'}</span>
                      </li>
                    ))}
                  </ul>
                </section>
              ))}
            </div>
          </section>
        </div>
      )}
    </>
  );
}
