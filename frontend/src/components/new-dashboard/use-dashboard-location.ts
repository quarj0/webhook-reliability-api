'use client';

import { useSyncExternalStore } from 'react';
import { pageTitles } from './dashboard-navigation';

type Environment = 'Production' | 'Testing';
type Section = keyof typeof pageTitles;

const locationChange = 'hookstride:dashboard-location';

function subscribe(onChange: () => void) {
  window.addEventListener(locationChange, onChange);
  window.addEventListener('popstate', onChange);
  return () => {
    window.removeEventListener(locationChange, onChange);
    window.removeEventListener('popstate', onChange);
  };
}

const getSearch = () => window.location.search;
const getServerSearch = () => null;

function isSection(value: string | null): value is Section {
  return value !== null && Object.hasOwn(pageTitles, value);
}

function setLocation(key: 'mode' | 'section', value: string) {
  const url = new URL(window.location.href);
  if (url.searchParams.get(key) === value) return;
  url.searchParams.set(key, value);
  // Mode and section are local dashboard choices; don't reload the route or add history entries.
  window.history.replaceState(null, '', url);
  window.dispatchEvent(new Event(locationChange));
}

export function useDashboardLocation(initialEnvironment: Environment) {
  const search = useSyncExternalStore(subscribe, getSearch, getServerSearch);
  const params = new URLSearchParams(search ?? '');
  const mode = params.get('mode');
  const section = params.get('section');
  return {
    ready: search !== null,
    activeEnvironment: mode === 'production' ? 'Production' : mode === 'testing' ? 'Testing' : initialEnvironment,
    activeNav: isSection(section) ? section : 'overview',
    setActiveEnvironment: (environment: Environment) => {
      if (environment === 'Production' || environment === 'Testing') {
        setLocation('mode', environment.toLowerCase());
      }
    },
    setActiveNav: (section: Section) => {
      if (isSection(section)) setLocation('section', section);
    },
  };
}
