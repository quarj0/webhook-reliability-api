"use client";

import { useCallback, useEffect, useState } from "react";
import type { AccountProfile } from "@/lib/account-profile";
import { liveRequest } from "./live-dashboard-api";

type Session = { id: string; device: string | null; ip: string | null; last_active: string | null; current: boolean };
type Profile = AccountProfile;
type Page = { sessions: Session[]; has_more: boolean; next_page: number | null };
type Result = {
  user: Profile; session_page: Page | null;
  capabilities: { profile: boolean; deletion: boolean; emailChange?: boolean };
};
type State = {
  user: Profile | null; sessions: Session[] | null; nextPage: number | null;
  capabilities: { profile: boolean; deletion: boolean; emailChange?: boolean }; loading: boolean; error: string; identityDenied: boolean;
};
const empty: State = {
  user: null, sessions: null, nextPage: null,
  capabilities: { profile: false, deletion: false }, loading: true, error: "", identityDenied: false,
};
export const accountPath = "/api/dashboard/account";

export function useLiveAccount(enabled: boolean) {
  const [state, setState] = useState<State>(empty);
  const [page, setPage] = useState(1);
  const [version, setVersion] = useState(0);
  const refresh = useCallback(() => {
    setState({ ...empty });
    setPage(1);
    setVersion(v => v + 1);
  }, []);
  const loadMore = useCallback(() => {
    if (!state.loading && state.nextPage) {
      setState(prev => ({ ...prev, loading: true, error: "" }));
      setPage(state.nextPage);
      setVersion(v => v + 1);
    }
  }, [state.loading, state.nextPage]);

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    liveRequest(accountPath + "?page=" + page, { signal: controller.signal })
      .then((data: Result) => {
        if (controller.signal.aborted) return;
        setState(prev => {
          const incoming = data.session_page?.sessions;
          const sessions = !incoming ? null : page === 1 ? incoming :
            Array.from(new Map([...(prev.sessions ?? []), ...incoming].map(item => [item.id, item])).values());
          return {
            user: data.user, sessions, nextPage: data.session_page?.next_page ?? null,
            capabilities: data.capabilities, loading: false, error: "", identityDenied: false,
          };
        });
      })
      .catch((error: Error) => {
        if (!controller.signal.aborted) {
          const status = (error as Error & { status?: number }).status;
          const identityDenied = status === 401 || status === 403 || status === 410;
          setState({ ...empty, loading: false, error: error.message || "Account unavailable.", identityDenied });
          if (status === 401) window.location.replace("/login");
        }
      });
    return () => controller.abort();
  }, [enabled, page, version]);

  return { ...state, refresh, loadMore };
}

export function sessionDisplay(session: Session) {
  const instant = session.last_active ? new Date(session.last_active) : null;
  return {
    id: session.id,
    device: session.device || "Unknown device",
    ip: session.ip || "Not recorded",
    lastActive: instant && !Number.isNaN(instant.valueOf()) ? instant.toLocaleString() : "Unknown",
    current: session.current,
  };
}
