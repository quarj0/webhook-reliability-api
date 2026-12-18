'use client';

import { Check, ChevronDown } from 'lucide-react';
import { useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from 'react';

type Option = { value: string; label: string; disabled?: boolean };
type Group = { label?: string; options: readonly Option[] };

export function CompactSelect({ label, value, onChange, groups }: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  groups: readonly Group[];
}) {
  const id = useId();
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const initialValue = useRef<string | undefined>(undefined);
  const typeahead = useRef({ text: '', time: 0 });
  const [open, setOpen] = useState(false);
  const options = groups.flatMap(group => group.options);
  const selected = options.find(option => option.value === value);
  const enabled = options.filter(option => !option.disabled);

  function show(fromEnd = false) {
    initialValue.current = (selected && !selected.disabled ? selected : fromEnd ? enabled.at(-1) : enabled[0])?.value;
    typeahead.current = { text: '', time: 0 };
    setOpen(true);
  }

  function dismiss() {
    trigger.current?.focus({ preventScroll: true });
    setOpen(false);
  }

  useLayoutEffect(() => {
    const menu = list.current;
    const button = trigger.current;
    if (!open || !menu || !button) return;

    function place() {
      if (!menu || !button) return;
      const anchor = button.getBoundingClientRect();
      const dialog = button.closest('[role="dialog"]')?.getBoundingClientRect();
      const viewport = window.visualViewport;
      const viewportTop = viewport?.offsetTop ?? 0;
      const viewportBottom = viewportTop + (viewport?.height ?? window.innerHeight);
      const top = Math.max(viewportTop, dialog?.top ?? viewportTop) + 8;
      const bottom = Math.min(viewportBottom, dialog?.bottom ?? viewportBottom) - 8;
      if (anchor.bottom <= top || anchor.top >= bottom) {
        setOpen(false);
        return;
      }
      const gap = 4;
      const below = bottom - anchor.bottom - gap;
      const above = anchor.top - top - gap;
      menu.style.width = `${anchor.width}px`;
      const desired = Math.min(192, menu.scrollHeight + 2);
      const opensAbove = below < desired && above > below;
      const height = Math.max(0, Math.min(desired, opensAbove ? above : below));
      Object.assign(menu.style, {
        left: `${anchor.left}px`,
        maxHeight: `${height}px`,
        top: `${opensAbove ? anchor.top - gap - height : anchor.bottom + gap}px`,
      });
    }

    place();
    const first = Array.from(menu.querySelectorAll<HTMLButtonElement>('[role="option"]:enabled'))
      .find(option => option.value === initialValue.current);
    if (first) focusOption(menu, first);
    else menu.focus({ preventScroll: true });

    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener('pointerdown', outside);
    window.addEventListener('resize', place);
    window.addEventListener('scroll', place, true);
    window.visualViewport?.addEventListener('resize', place);
    window.visualViewport?.addEventListener('scroll', place);
    return () => {
      document.removeEventListener('pointerdown', outside);
      window.removeEventListener('resize', place);
      window.removeEventListener('scroll', place, true);
      window.visualViewport?.removeEventListener('resize', place);
      window.visualViewport?.removeEventListener('scroll', place);
    };
  }, [open]);

  function onListKey(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      dismiss();
      return;
    }
    if (event.key === 'Tab') {
      // Restore the trigger before the browser advances to the next form control.
      dismiss();
      return;
    }
    const items = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="option"]:enabled'));
    if (!items.length) return;
    const index = items.findIndex(item => item === document.activeElement);
    let next: number;
    switch (event.key) {
      case 'ArrowDown': next = Math.min(index + 1, items.length - 1); break;
      case 'ArrowUp': next = Math.max(index - 1, 0); break;
      case 'Home': next = 0; break;
      case 'End': next = items.length - 1; break;
      default: {
        if (event.key.length !== 1 || event.key === ' ' || event.ctrlKey || event.altKey || event.metaKey) return;
        const key = event.key.toLocaleLowerCase();
        const time = Date.now();
        const previous = typeahead.current;
        const prefix = time - previous.time < 650 && previous.text !== key ? previous.text + key : key;
        typeahead.current = { text: prefix, time };
        const start = prefix.length === 1 ? index + 1 : Math.max(index, 0);
        const offset = items.findIndex((_, i) => items[(start + i) % items.length].textContent?.trim().toLocaleLowerCase().startsWith(prefix));
        if (offset < 0) return;
        next = (start + offset) % items.length;
      }
    }
    event.preventDefault();
    focusOption(event.currentTarget, items[next]);
  }

  return (
    <div ref={root} onBlur={event => {
      if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setOpen(false);
    }}>
      <button ref={trigger} type="button" aria-label={label} aria-haspopup="listbox" aria-expanded={open}
        aria-controls={open ? id : undefined} aria-describedby={id + '-value'} disabled={!enabled.length}
        onClick={() => open ? dismiss() : show()}
        onKeyDown={event => {
          if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            if (!open) show(event.key === 'ArrowUp');
          }
        }}
        className="flex w-full min-w-0 items-center justify-between gap-2 rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-left text-xs text-zinc-100 disabled:opacity-50"
      >
        <span id={id + '-value'} className="truncate" title={selected?.label}>{selected?.label ?? 'Select an option'}</span>
        <ChevronDown aria-hidden="true" className="size-3 shrink-0" />
      </button>
      {open && (
        <div ref={list} id={id} role="listbox" aria-label={label} tabIndex={-1} onKeyDown={onListKey}
          className="fixed z-[60] max-h-48 overflow-x-hidden overflow-y-auto overscroll-contain rounded-lg border border-zinc-700 bg-[#18181b] p-1 shadow-lg"
        >
          {groups.map(group => (
            <div key={group.label ?? ''} role={group.label ? 'group' : 'presentation'} aria-label={group.label}>
              {group.label && <div aria-hidden="true" className="px-2 pt-1.5 pb-0.5 text-[11px] font-semibold text-zinc-400">{group.label}</div>}
              {group.options.map(option => (
                <button key={option.value} type="button" role="option" value={option.value}
                  tabIndex={-1} disabled={option.disabled} aria-selected={option.value === value}
                  onClick={() => { onChange(option.value); dismiss(); }}
                  className="hs-compact-option flex min-h-7 w-full items-center justify-between gap-2 rounded px-2 py-1 text-left text-xs text-zinc-200 enabled:hover:bg-zinc-700 focus:bg-zinc-700 disabled:opacity-50 aria-selected:text-indigo-200"
                >
                  <span className="min-w-0 wrap-anywhere">{option.label}</span>
                  {option.value === value && <Check aria-hidden="true" className="size-3 shrink-0" />}
                </button>
              ))}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function focusOption(list: HTMLDivElement, option: HTMLButtonElement) {
  option.focus({ preventScroll: true });
  const row = option.getBoundingClientRect();
  const viewport = list.getBoundingClientRect();
  if (row.top < viewport.top + 2) list.scrollTop -= viewport.top + 2 - row.top;
  if (row.bottom > viewport.bottom - 2) list.scrollTop += row.bottom - viewport.bottom + 2;
}
