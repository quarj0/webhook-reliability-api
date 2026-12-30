"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Search, X } from "lucide-react";
import type { NavSection } from "./dashboard-sidebar";

export function NavigationSearch({ sections, select, compact = false }: {
  sections: NavSection[];
  select: (id: string) => void;
  compact?: boolean;
}) {
  const uid = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const matches = sections.flatMap(section => section.items.map(item => ({...item, group:section.label})))
    .filter(item => query.trim().toLowerCase().split(/\s+/).every(word =>
      (item.label+" "+item.id+" "+item.group).toLowerCase().includes(word)));
  function open() {
    if (document.querySelector("dialog[open]")) return;
    setQuery(""); setIndex(0);
    dialog.current?.showModal();
    field.current?.focus();
  }
  useEffect(() => {
    function shortcut(e: KeyboardEvent) {
      if (e.defaultPrevented || e.isComposing || e.altKey || e.shiftKey ||
          !(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== "k") return;
      if (!field.current?.closest("aside")?.getClientRects().length) return;
      e.preventDefault();
      if (!e.repeat) open();
    }
    window.addEventListener("keydown",shortcut);
    return () => window.removeEventListener("keydown",shortcut);
  }, []);
  useEffect(() => {
    dialog.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({block:"nearest"});
  }, [index,query]);
  function choose(id: string) {
    dialog.current?.close();
    select(id);
  }
  return <>
    <button type="button" title="Find a page (Ctrl+K)" aria-label="Find a page" aria-keyshortcuts="Control+k Meta+k"
      onClick={open} className="flex w-full items-center justify-center gap-2 rounded-lg border border-zinc-800 px-2 py-2 text-xs text-zinc-400 hover:bg-zinc-900 hover:text-white">
      <Search size={15}/>{!compact && <>Find a page<kbd className="ml-auto text-[10px]">Ctrl K</kbd></>}
    </button>
    <dialog ref={dialog} aria-label="Dashboard navigation" onClick={e=>{if(e.target===dialog.current) dialog.current.close();}}
      className="fixed inset-0 m-auto w-[min(92vw,30rem)] rounded-xl border border-zinc-700 bg-[#111113] text-zinc-100 shadow-2xl backdrop:bg-black/65">
      <div className="flex items-center gap-3 border-b border-zinc-800 p-4">
        <Search size={18} className="text-zinc-400"/>
        <input ref={field} aria-label="Search pages" role="combobox" aria-expanded="true" aria-controls={uid}
          aria-activedescendant={matches[index] ? uid+"-choice-"+matches[index].id : undefined}
          className="min-w-0 flex-1 bg-transparent text-sm outline-none" placeholder="Find a dashboard page…" value={query}
          onChange={e=>{setQuery(e.target.value);setIndex(0);}}
          onKeyDown={e=>{
            if (!matches.length || e.nativeEvent.isComposing) return;
            if(e.key==="Enter" && matches[index]) choose(matches[index].id);
            if(e.key==="ArrowDown" || e.key==="ArrowUp"){
              e.preventDefault();
              setIndex((index+(e.key==="ArrowDown"?1:-1)+matches.length)%matches.length);
            }
          }}/>
        <button type="button" aria-label="Close page search" onClick={()=>dialog.current?.close()}><X size={16}/></button>
      </div>
      <div id={uid} role="listbox" aria-label="Dashboard pages" className="max-h-[55dvh] overflow-auto p-2">
        {matches.map(({id,icon:Icon,label,group},i)=><button type="button" key={id} id={uid+"-choice-"+id}
          role="option" tabIndex={-1} aria-selected={i===index} onClick={()=>choose(id)}
          className="flex w-full items-center gap-3 rounded-lg p-3 text-left text-sm hover:bg-zinc-800 aria-selected:bg-indigo-500/20 aria-selected:text-indigo-200">
          <Icon size={16}/>{label}<span className="ml-auto hidden text-xs text-zinc-400 sm:block">{group}</span>
        </button>)}
      </div>
      {!matches.length && <p role="status" className="px-5 pb-5 text-sm text-zinc-400">No matching pages</p>}
    </dialog>
  </>;
}
