"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
} from "react";

export const EMPTY_RESOURCE_LIST: readonly unknown[] = Object.freeze([]);
export const STORAGE_PREFIX = "hookstride.dashboard.preview.v2";
export const LiveStateContext = createContext<boolean>(false);

export function slugSafe(name: string): boolean {
  return /[a-z0-9]/i.test(name);
}

export function generatePreviewSigningSecret(): string {
  return (
    "whsec_" +
    Array.from(crypto.getRandomValues(new Uint8Array(32)), (byte) =>
      byte.toString(16).padStart(2, "0"),
    ).join("")
  );
}

export function storageKey(environment: string, field: string): string {
  return `${STORAGE_PREFIX}:${environment}:${field}`;
}

export function readPreviewState<T>(
  environment: string,
  field: string,
  initial: T,
): T {
  try {
    const stored = window.localStorage.getItem(storageKey(environment, field));
    if (stored !== null) return JSON.parse(stored) as T;
  } catch (error) {
    console.error("Unable to read dashboard preview state", error);
  }
  return initial;
}

export function usePersistentState<T>(
  environment: string,
  field: string,
  initial: T,
): [T, React.Dispatch<React.SetStateAction<T>>] {
  const live = useContext(LiveStateContext);
  const [value, setValue] = useState<T>(() =>
    live ? initial : readPreviewState(environment, field, initial),
  );
  useEffect(() => {
    if (live) return;
    try {
      window.localStorage.setItem(
        storageKey(environment, field),
        JSON.stringify(value),
      );
    } catch (error) {
      console.error("Unable to persist dashboard preview state", error);
      window.dispatchEvent(new CustomEvent("hookstride-preview-storage-error"));
    }
  }, [environment, field, value, live]);

  const noop: React.Dispatch<React.SetStateAction<T>> = () => {};
  return [value, live && field !== "selected-project" ? noop : setValue];
}

export function useScopedValue<T>(
  scope: string,
  field: string,
  initial: T,
): [T, (update: T | ((prev: T) => T)) => void, (projectId: string) => void] {
  const environment = scope.split(":")[0];
  const [records, setRecords] = usePersistentState<Record<string, T>>(
    environment,
    field,
    {},
  );
  const value = Object.prototype.hasOwnProperty.call(records, scope)
    ? records[scope]
    : initial;

  const setValue = useCallback(
    (update: T | ((prev: T) => T)) => {
      setRecords((previous) => {
        const current = Object.prototype.hasOwnProperty.call(previous, scope)
          ? previous[scope]
          : initial;
        return {
          ...previous,
          [scope]:
            typeof update === "function"
              ? (update as (p: T) => T)(current)
              : update,
        };
      });
    },
    [scope, initial, setRecords],
  );

  const removeProject = useCallback(
    (projectId: string) => {
      setRecords((previous) => {
        const next = { ...previous };
        delete next[`${environment}:${projectId}`];
        return next;
      });
    },
    [environment, setRecords],
  );

  return [value, setValue, removeProject];
}

export function useScopedList<T>(
  scope: string,
  field: string,
  seed: Record<string, T[]>,
): [
  T[],
  (update: T[] | ((prev: T[]) => T[])) => void,
  (projectId: string) => void,
  Record<string, T[]>,
] {
  const environment = scope.split(":")[0];
  const [records, setRecords] = usePersistentState<Record<string, T[]>>(
    environment,
    field,
    seed,
  );
  const items = records[scope] || (EMPTY_RESOURCE_LIST as T[]);

  const setItems = useCallback(
    (update: T[] | ((prev: T[]) => T[])) => {
      setRecords((previous) => {
        const current = previous[scope] || (EMPTY_RESOURCE_LIST as T[]);
        const next =
          typeof update === "function"
            ? (update as (p: T[]) => T[])(current)
            : update;
        return { ...previous, [scope]: next };
      });
    },
    [scope, setRecords],
  );

  const removeProject = useCallback(
    (projectId: string) => {
      setRecords((previous) => {
        const next = { ...previous };
        delete next[`${environment}:${projectId}`];
        return next;
      });
    },
    [environment, setRecords],
  );

  return [items, setItems, removeProject, records];
}
