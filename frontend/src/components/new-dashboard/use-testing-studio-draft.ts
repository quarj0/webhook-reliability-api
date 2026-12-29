"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  matchedTestingStudioDraft, testingDraftScope, studioScopeHeaders, validTestingStudioConfiguration,
  fetchStudioPreference, type TestingConfiguration,
} from "@/lib/studio-draft";

type Phase = "loading" | "ready" | "saving" | "unavailable" | "conflict" | "uncertain" | "credential";
type Cursor = { revision: string | null; saved: string | null; scope: string; rejectedVersion?: number };
const delay = 850;

export function useTestingStudioDraft(actor:string, workspace:string, project:string,
  initial:TestingConfiguration, activeSources:string[], activeDestinations:string[]) {
  const scope = useMemo(() => testingDraftScope(actor,workspace,project), [actor,workspace,project]);
  const scopeKey = scope ? JSON.stringify(scope) : "";
  const [draft, setDraft] = useState(initial);
  const [edited, setEdited] = useState(false);
  const [editVersion, setEditVersion] = useState(0);
  const [rejectedVersion, setRejectedVersion] = useState<number | null>(null);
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
        const response = await fetchStudioPreference(url, {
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
        setEditVersion(0);
        setRejectedVersion(null);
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
    setEditVersion(version => version + 1);
  };
  const serialized = useMemo(() => JSON.stringify(draft), [draft]);
  const validDraft = useMemo(() => validTestingStudioConfiguration(draft), [draft]);
  const valid = (draft.mode === "source" ? activeSources : activeDestinations).includes(draft.target) && validDraft;
  const dirty = edited && serialized !== saved;
  const save = useCallback(async (explicitDispatch = false) => {
    if (!scope || !valid || (!dirty && !explicitDispatch)) return;
    // One in-flight save per page scope. A later edit waits for the current
    // confirmed revision rather than racing the original write.
    if (pending.current) await pending.current;
    const controller = lifetime.current;
    const current = cursor.current;
    if (!controller || controller.signal.aborted || !current || current.scope !== scopeKey ||
        current.saved === serialized || current.rejectedVersion === editVersion || pending.current) return;
    const write = async () => {
      setPhase("saving");
      try {
        const response = await fetchStudioPreference(url, {
          method:"PUT", cache:"no-store", credentials:"same-origin",
          headers:{...studioScopeHeaders(scope), "Content-Type":"application/json"},
          body:JSON.stringify({revision:current.revision, ...draft}),
          signal:AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]),
        });
        const body = response.status === 200 || response.status === 400
          ? await response.json().catch(() => null) : null;
        const receipt = response.status === 200
          ? matchedTestingStudioDraft(body, scope, true) : null;
        if (controller.signal.aborted) return;
        if (!receipt) {
          if (response.status === 400 && body?.code === "STUDIO_CREDENTIAL_NOT_SAVED") {
            // This known rejection did not commit. Retain its revision and
            // only retry after an explicit edit; keep no extra rejected payload.
            cursor.current = {...current, rejectedVersion:editVersion};
            setRejectedVersion(editVersion);
            setPhase("credential");
            return;
          }
          // Do not retry or fetch-and-overwrite after any uncertain write.
          // The request may have committed or another tab may own the revision.
          cursor.current = null;
          setPhase(response.status === 409 ? "conflict" : "uncertain");
          return;
        }
        cursor.current = {revision:receipt.revision, saved:serialized, scope:scopeKey};
        setSaved(serialized);
        setRejectedVersion(null);
        setPhase("ready");
      } catch {
        if (!controller.signal.aborted) {
          cursor.current = null;
          setPhase("uncertain");
        }
      }
    };
    const promise = write();
    pending.current = promise;
    try { await promise; }
    finally { if (pending.current === promise) pending.current = null; }
  }, [scope, scopeKey, url, valid, dirty, serialized, draft, editVersion]);

  const maySave = phase === "ready" || (phase === "credential" && rejectedVersion !== editVersion);
  useEffect(() => {
    if (!maySave || !dirty || !valid) return;
    const timer = setTimeout(() => { void save(); }, delay);
    return () => clearTimeout(timer);
  }, [maySave, dirty, valid, save]);

  const loading = Boolean(scope && phase === "loading");
  let message = "Saved configuration unavailable until your account refreshes.";
  if (scope) {
    if (phase === "loading") message = "Loading your saved configuration…";
    else if (phase === "saving") message = "Saving configuration…";
    else if (phase === "conflict") message = "Configuration changed elsewhere. Reload before saving. Your unsaved edits are not stored.";
    else if (phase === "credential" && rejectedVersion === editVersion) message = "Remove Hookstride credentials from the configuration before saving.";
    else if (phase === "uncertain") message = "Save could not be confirmed. Reload to check your last saved configuration before saving again.";
    else if (phase === "unavailable") message = "Saved configuration could not be loaded. Simulation access is checked separately. Reload before saving edits.";
    else if (dirty) message = valid ? "Configuration not saved yet." : "Choose an active Testing resource and enter valid JSON to save.";
    else if (saved) message = "Last configuration saved for this project.";
    else message = "Your last valid configuration will be saved here.";
  }
  return {draft, edit, save, loading, message, canSave:maySave && dirty && valid};
}
