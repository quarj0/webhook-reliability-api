"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { publicAccountId, type AccountProfile } from "@/lib/account-profile";
import { liveRequest } from "./live-dashboard-api";

type Session = { id: string; device: string | null; ip: string | null; current_ip?: string; last_active: string | null; current: boolean };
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
  const receiptActor = useRef<string | null>(null);
  const paginationActor = useRef<string | null>(null);
  const refresh = useCallback(() => {
    receiptActor.current = null;
    paginationActor.current = null;
    setState({ ...empty });
    setPage(1);
    setVersion(v => v + 1);
  }, []);
  const loadMore = useCallback(() => {
    const actor = publicAccountId(state.user);
    if (actor && actor === receiptActor.current && !state.loading && state.nextPage) {
      paginationActor.current = actor;
      setState(prev => ({ ...prev, loading: true, error: "" }));
      setPage(state.nextPage);
      setVersion(v => v + 1);
    }
  }, [state.loading, state.nextPage, state.user]);

  useEffect(() => {
    if (!enabled) {
      receiptActor.current = null;
      paginationActor.current = null;
      setState(empty);
      setPage(1);
      return;
    }
    const controller = new AbortController();
    const expectedActor = page > 1 ? paginationActor.current : null;
    liveRequest(accountPath + "?page=" + page, { signal: controller.signal })
      .then((data: Result) => {
        if (controller.signal.aborted) return;
        const actor = publicAccountId(data.user);
        if (page > 1 && (!expectedActor || actor !== expectedActor || receiptActor.current !== expectedActor)) {
          // A session may rotate while a paginated request is in flight. No
          // old actor rows or page-two controls survive an unbound receipt.
          receiptActor.current = null;
          paginationActor.current = null;
          setState({ ...empty });
          setPage(1);
          return;
        }
        receiptActor.current = actor;
        setState(prev => {
          if (page > 1 && publicAccountId(prev.user) !== expectedActor)
            return { ...empty, loading: false, error: "Refresh to verify this session." };
          const incoming = data.session_page?.sessions;
          const sessions = !incoming ? null : page === 1 ? incoming :
            Array.from(new Map([...(prev.sessions ?? []), ...incoming].map(item => [item.id, item])).values());
          return {
            user: data.user, sessions, nextPage: actor ? data.session_page?.next_page ?? null : null,
            capabilities: data.capabilities, loading: false, error: "", identityDenied: false,
          };
        });
      })
      .catch((error: Error) => {
        if (!controller.signal.aborted) {
          receiptActor.current = null;
          paginationActor.current = null;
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
    ip: session.ip || (session.current && session.current_ip) || null,
    currentIpOnly: !session.ip && session.current && !!session.current_ip,
    lastActive: "Unknown",
    lastActiveAt: instant && Number.isFinite(instant.valueOf()) ? session.last_active : null,
    current: session.current,
  };
}
