"use client";

import { useEffect, useSyncExternalStore } from "react";

// Reuse the persisted preference from Django's docs, now for every Hookstride page.
const STORAGE_KEY = "webhook-docs-theme";
const CHANGE_EVENT = "hookstride-theme-change";
type Theme = "light" | "dark";

function getTheme(): Theme {
  if (typeof window === "undefined") return "light";
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY);
    if (saved === "light" || saved === "dark") return saved;
  } catch {
    /* Storage may be blocked. The in-memory document theme still works. */
  }
  return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
}

function subscribe(listener: () => void) {
  window.addEventListener(CHANGE_EVENT, listener);
  window.addEventListener("storage", listener);
  return () => {
    window.removeEventListener(CHANGE_EVENT, listener);
    window.removeEventListener("storage", listener);
  };
}

function persistTheme(theme: Theme) {
  document.documentElement.dataset.theme = theme;
  document.documentElement.style.colorScheme = theme;
  try {
    localStorage.setItem(STORAGE_KEY, theme);
  } catch {
    /* Still apply to this page. */
  }
  window.dispatchEvent(new Event(CHANGE_EVENT));
}

/** A shared theme snapshot; no duplicated per-page state or mount setState. */
export function useHookstrideTheme() {
  const theme = useSyncExternalStore(subscribe, getTheme, () => "light");
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.style.colorScheme = theme;
  }, [theme]);
  return {
    theme,
    toggleTheme: () => persistTheme(theme === "dark" ? "light" : "dark"),
  };
}

/** Mount once so pages without a visible toggle still inherit a saved preference. */
export function ThemeRoot({ children }: { children: React.ReactNode }) {
  useHookstrideTheme();
  return <>{children}</>;
}

export function ThemeToggle({ className = "" }: { className?: string }) {
  const { theme, toggleTheme } = useHookstrideTheme();
  const label =
    theme === "dark" ? "Switch to light mode" : "Switch to dark mode";
  return (
    <button
      type="button"
      className={("theme-toggle " + className).trim()}
      data-hs-theme-toggle=""
      suppressHydrationWarning
      onClick={toggleTheme}
      aria-label={label}
      aria-pressed={theme === "dark"}
      title={label}
    >
      <span aria-hidden="true">◐</span>
    </button>
  );
}
