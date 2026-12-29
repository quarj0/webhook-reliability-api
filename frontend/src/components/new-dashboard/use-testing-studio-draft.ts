"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  matchedTestingStudioDraft, testingDraftScope, studioScopeHeaders, validTestingStudioConfiguration,
  type TestingConfiguration,
} from "@/lib/studio-draft";

type Phase = "loading" | "ready" | "saving" | "unavailable" | "conflict";
type Cursor = { revision: string | null; saved: string | null; scope: string };
const delay = 850;

export function useTestingStudioDraft(actor:string, workspace:string, project:string,
  initial:TestingConfiguration, activeSources:string[], activeDestinations:string[]) {
  const scope = useMemo(() => testingDraftScope(actor,workspace,project), [actor,workspace,project]);
  const scopeKey = scope ? JSON.stringify(scope) : "";
  const [draft, setDraft] = useState(initial);
  const [edited, setEdited] = useState(false);
  const [phase, setPhase] = useState<Phase>("loading");
  const cursor = useRef<Cursor | null>(null);
  const lifetime = useRef<AbortController | null>(null);
  const pending = useRef<Promise<void> | null>(null);
  const url = `/api/testing/workspaces/${workspace}/projects/${project}/studio-draft`;
  const [saved, setSaved] = useState<string | null>(null);

  useEffect(() => {
    if (!scope) return;
    const controller = new AbortController();
    lifetime.current = controller;
    cursor.current = null;
    const restore = async () => {
      try {
        const response = await fetch(url, {
          cache:"no-store", credentials:"same-origin", headers:studioScopeHeaders(scope),
          signal:AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]),
        });
        const result = response.status === 200
          ? matchedTestingStudioDraft(await response.json(), scope, false) : null;
        if (controller.signal.aborted) return;
        if (!result) { setPhase("unavailable"); return; }
        const configuration = result.draft ?? initial;
        const serialized = result.draft ? JSON.stringify(configuration) : null;
        cursor.current = {revision:result.revision, saved:serialized, scope:scopeKey};
        setDraft(configuration);
        setSaved(serialized);
        setEdited(false);
        setPhase("ready");
      } catch {
        if (!controller.signal.aborted) setPhase("unavailable");
      }
    };
    const reauthorizeRestoredPage = (event: PageTransitionEvent) => {
      if (event.persisted) window.location.reload();
    };
    window.addEventListener("pageshow", reauthorizeRestoredPage);
    void restore();
    return () => {
      window.removeEventListener("pageshow", reauthorizeRestoredPage);
      controller.abort();
      if (lifetime.current === controller) {
        cursor.current = null;
        lifetime.current = null;
      }
    };
  }, [scope, scopeKey, initial, url]);

  const edit = (fields: Partial<TestingConfiguration>) => {
    setDraft(current => ({...current, ...fields}));
    setEdited(true);
  };
  const serialized = JSON.stringify(draft);
  const valid = (draft.mode === "source" ? activeSources : activeDestinations).includes(draft.target) && validTestingStudioConfiguration(draft);
  const dirty = edited && serialized !== saved;
  const save = useCallback(async () => {
    if (!scope || !valid || !dirty) return;
    // One in-flight save per page scope. A later edit waits for the current
    // confirmed revision rather than racing the original write.
    if (pending.current) await pending.current;
    const controller = lifetime.current;
    const current = cursor.current;
    if (!controller || controller.signal.aborted || !current || current.scope !== scopeKey ||
        current.saved === serialized || pending.current) return;
    const write = async () => {
      setPhase("saving");
      try {
        const response = await fetch(url, {
          method:"PUT", cache:"no-store", credentials:"same-origin",
          headers:{...studioScopeHeaders(scope), "Content-Type":"application/json"},
          body:JSON.stringify({revision:current.revision, ...draft}),
          signal:AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]),
        });
        const receipt = response.status === 200
          ? matchedTestingStudioDraft(await response.json(), scope, true) : null;
        if (controller.signal.aborted) return;
        if (!receipt) {
          // Do not retry or fetch-and-overwrite after any uncertain write.
          // The request may have committed or another tab may own the revision.
          cursor.current = null;
          setPhase(response.status === 409 ? "conflict" : "unavailable");
          return;
        }
        cursor.current = {revision:receipt.revision, saved:serialized, scope:scopeKey};
        setSaved(serialized);
        setPhase("ready");
      } catch {
        if (!controller.signal.aborted) {
          cursor.current = null;
          setPhase("unavailable");
        }
      }
    };
    const promise = write();
    pending.current = promise;
    try { await promise; }
    finally { if (pending.current === promise) pending.current = null; }
  }, [scope, scopeKey, url, valid, dirty, serialized, draft]);

  useEffect(() => {
    if (phase !== "ready" || !dirty || !valid) return;
    const timer = setTimeout(() => { void save(); }, delay);
    return () => clearTimeout(timer);
  }, [phase, dirty, valid, save]);

  const loading = Boolean(scope && phase === "loading");
  let message = "Saved configuration unavailable until your account refreshes.";
  if (scope) {
    if (phase === "loading") message = "Loading your saved configuration…";
    else if (phase === "saving") message = "Saving configuration…";
    else if (phase === "conflict") message = "Configuration changed elsewhere. Reload before saving. Your unsaved edits are not stored.";
    else if (phase === "unavailable") message = "Saved configuration unavailable. You can still run simulations. Unsaved edits won’t be restored until saved.";
    else if (dirty) message = valid ? "Configuration not saved yet." : "Choose an active Testing resource and enter valid JSON to save.";
    else if (saved) message = "Last configuration saved for this project.";
    else message = "Your last valid configuration will be saved here.";
  }
  return {draft, edit, save, loading, message, canSave:phase === "ready" && dirty && valid};
}
