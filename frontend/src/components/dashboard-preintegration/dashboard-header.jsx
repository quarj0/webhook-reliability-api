'use client';
import { Menu, Search, Send } from 'lucide-react';
import { LogoutButton } from '../logout-button';

export function DashboardHeader({ title, activeEnvironment, activeProject, projectLoading = false, setMobileNavOpen, setActiveNav, authenticated = false }) {
  return (
    <header className="hs-dashboard-toolbar min-h-14 px-3 sm:px-6 border-b border-zinc-800/90 bg-[#09090b]/95 backdrop-blur sticky top-0 z-20 shrink-0 flex items-center justify-between gap-3">
      <div className="hs-toolbar-context flex items-center gap-2.5 min-w-0">
        <button
          type="button"
          onClick={() => setMobileNavOpen(true)}
          className="hs-toolbar-control hs-toolbar-menu lg:hidden inline-flex items-center justify-center h-11 w-11 rounded-lg bg-[#111113] hover:bg-zinc-900 border border-zinc-800 text-zinc-200 cursor-pointer shrink-0"
          aria-label="Open navigation menu"
        >
          <Menu className="w-4 h-4" />
        </button>

        <h1 className="hs-toolbar-heading text-sm sm:text-base font-semibold tracking-tight text-zinc-100 truncate">
          {title}
        </h1>
        {activeProject ? (
          <span className="hs-toolbar-project hidden sm:inline-flex items-center px-2 py-0.5 rounded text-[11px] font-mono bg-zinc-900 border border-zinc-800 text-zinc-400 shrink-0">
            {activeProject.slug}
          </span>
        ) : projectLoading ? (
          <span aria-hidden="true" className="hidden sm:inline-block h-5 w-16 rounded bg-zinc-800/80 animate-pulse" />
        ) : (
          <span className="hidden sm:inline-flex items-center px-2 py-0.5 rounded text-[11px] font-mono bg-amber-500/10 border border-amber-500/25 text-amber-300 shrink-0">
            no-project
          </span>
        )}
      </div>

      <div className="hs-toolbar-actions flex items-center gap-2 sm:gap-2.5 shrink-0">
        <button
          type="button"
          onClick={() => setMobileNavOpen(true)}
          className={`hs-toolbar-control hs-toolbar-mode lg:hidden inline-flex items-center gap-1.5 h-11 px-2.5 rounded-md text-[11px] font-mono border cursor-pointer ${
            activeEnvironment === 'Production'
              ? 'bg-emerald-500/12 text-emerald-300 border-emerald-500/25'
              : 'bg-amber-500/12 text-amber-300 border-amber-500/25'
          }`}
        >
          <span
            className={`w-1.5 h-1.5 rounded-full ${
              activeEnvironment === 'Production' ? 'bg-emerald-400' : 'bg-amber-400'
            }`}
          />
          {activeEnvironment === 'Production' ? 'Prod' : 'Test'}
        </button>

        <button
          aria-label="Search event logs" onClick={() => setActiveNav('logs')}
          className="hs-toolbar-control hidden md:flex items-center gap-2 h-11 px-3 rounded-lg bg-[#111113] hover:bg-zinc-900 border border-zinc-800 text-xs text-zinc-400 transition-colors cursor-pointer"
        >
          <Search className="w-3.5 h-3.5 text-zinc-500" />
          <span>Search event logs...</span>
          <kbd className="text-[10px] font-mono px-1.5 py-0.2 bg-zinc-900 border border-zinc-700 rounded text-zinc-500">
            /
          </kbd>
        </button>

        <button
          onClick={() => setActiveNav('test-studio')}
          aria-label="Send Test Event"
          className="hs-toolbar-control inline-flex items-center gap-1.5 h-11 px-2.5 sm:px-3 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white shadow-sm shadow-indigo-500/20 transition-colors cursor-pointer"
        >
          <Send className="w-3.5 h-3.5" />
          <span className="hidden sm:inline">Send Test Event</span>
        </button>

        <LogoutButton
          iconOnly
          authenticated={authenticated}
          className="hs-toolbar-control h-11 w-11 shrink-0 inline-flex items-center justify-center rounded-lg bg-[#111113] hover:bg-zinc-900 border border-zinc-800 text-zinc-300 cursor-pointer disabled:opacity-60"
        />
      </div>
    </header>
  );
}