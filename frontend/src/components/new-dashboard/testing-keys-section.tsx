"use client";

import { useEffect, useRef, useState } from "react";
import { ApiKeysSection } from "./api-keys-section";
import { liveRequest } from "./live-dashboard-api";
import { isPublicAccountId } from "@/lib/account-profile";
import { record, resource, testingId, type Inventory, type Resource } from "@/lib/testing-resources";

type Scope = { workspace: string; project: string };
type Action = "create" | "rotate" | "revoke" | "edit" | "delete";
type Payload = { name?: string; expires_days?: number; key_id?: string; confirmation_name?: string; scopes?: string[] };
const endpoint = "/api/dashboard/testing/resources";
const descriptions = {
  "events:read": "Read persisted Testing simulation history.",
  "events:write": "Submit signed Testing simulations without network delivery.",
};
const equalScopes = (a: string[] | undefined, b: string[] | undefined) =>
  !!a && !!b && a.length === b.length && [...a].sort().join(",") === [...b].sort().join(",");
const sameKey = (prior: Resource, row: Resource) =>
  prior.name === row.name && equalScopes(prior.scopes, row.scopes) &&
  Date.parse(prior.expires_at ?? "") === Date.parse(row.expires_at ?? "");
const issuedSecret = (value: unknown, row: Resource) =>
  typeof value === "string" && /^whtest_[a-f0-9]{64}$/.test(value) &&
  row.masked_key === value.slice(0, 15) + "…" + value.slice(-4);

export function TestingKeysSection({ scope, actor, role, inventory, loading, error, refresh }: {
  scope: Scope; actor: string | null; role: string; inventory: Inventory | null;
  loading: boolean; error: string; refresh: () => void;
}) {
  // Only exact backend mutation receipts can overlay the last confirmed
  // inventory. Never create browser-generated credentials or retain a secret
  // in this snapshot. A successful reread replaces the confirmed overlay.
  const [confirmed, setConfirmed] = useState<{ basis: Inventory; rows: Resource[]; revokedIds?: string[] } | null>(null);
  const [blocked, setBlocked] = useState<Inventory | null>(null);
  const active = useRef<AbortController | null>(null);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; active.current?.abort(); };
  }, []);
  const rows = inventory && confirmed?.basis === inventory ? confirmed.rows : inventory?.keys ?? [];
  const roleAllows = role === "owner" || role === "admin";
  const actorVerified = isPublicAccountId(actor);
  const authority = !!inventory && inventory.account_id === scope.workspace &&
    inventory.project_id === scope.project && inventory.can_manage_keys && roleAllows && actorVerified;
  const refreshing = !!inventory && confirmed?.basis === inventory;
  const canManage = authority && !loading && !error && !refreshing && blocked !== inventory;
  const scopeOptions = Array.from(new Set(inventory?.key_scopes ?? [])).filter((id): id is keyof typeof descriptions =>
    Object.prototype.hasOwnProperty.call(descriptions, id)).map(id => ({
      id, title: id === "events:read" ? "Read Testing simulations" : "Submit Testing simulations",
      desc: descriptions[id], group: "Testing simulations", available: true,
    }));
  const allowed = scopeOptions.map(option => option.id);

  async function mutate(action: Action, payload: Payload): Promise<{ id: string; key: string } | null> {
    if (!canManage || !inventory || active.current || action === "edit")
      throw new Error("Testing key access could not be verified.");
    const prior = rows.find(row => row.id === payload.key_id);
    let fields: Record<string, unknown>;
    if (action === "create") {
      if (typeof payload.name !== "string" || !payload.name.trim() || payload.name.length > 100 ||
          !Number.isInteger(payload.expires_days) || (payload.expires_days ?? 0) < 1 ||
          (payload.expires_days ?? 0) > 365 || !payload.scopes?.length ||
          new Set(payload.scopes).size !== payload.scopes.length ||
          payload.scopes.some(id => !allowed.includes(id as keyof typeof descriptions)))
        throw new Error("Select available Testing permissions and an expiration of 1–365 days.");
      fields = { name: payload.name.trim(), expires_days: payload.expires_days, scopes: [...payload.scopes] };
    } else {
      if (!prior || !testingId(prior.id) || (action === "delete" ? !prior.revoked_at : !!prior.revoked_at) ||
          action === "rotate" && Date.parse(prior.expires_at ?? "") <= Date.now())
        throw new Error("Refresh the Testing keys before changing this credential.");
      fields = { confirm_id: prior.id };
    }
    const controller = new AbortController();
    active.current = controller;
    try {
      const response = await liveRequest(endpoint, {
        method: "POST", signal: controller.signal,
        body: JSON.stringify({
          workspace_id: scope.workspace, project_id: scope.project, kind: "keys",
          action: action === "revoke" ? "delete" : action,
          ...(prior ? { id: prior.id } : {}), fields,
        }),
      });
      if (controller.signal.aborted || !alive.current) throw new Error("Testing scope changed.");
      if (action === "delete") {
        if (response !== null || !prior) throw new Error("Testing key deletion was not confirmed.");
        setConfirmed({ basis: inventory, rows: rows.filter(row => row.id !== prior.id) });
        refresh();
        return null;
      }
      if (!record(response)) throw new Error("Invalid Testing key receipt.");
      const row = resource(response.resource, scope.project, "keys");
      if (!row) throw new Error("Invalid Testing key scope.");
      if (action === "revoke") {
        if (!prior || row.id !== prior.id || !row.revoked_at || !sameKey(prior, row) || "secret" in response)
          throw new Error("Testing key revocation was not confirmed.");
        setConfirmed({ basis: inventory, rows: rows.map(item => item.id === prior.id ? row : item) });
        refresh();
        return null;
      }
      if (row.revoked_at !== null || rows.some(item => item.id === row.id) ||
          !issuedSecret(response.secret, row) ||
          (action === "create" ? row.name !== fields.name || !equalScopes(row.scopes, payload.scopes)
            : !prior || !sameKey(prior, row)))
        throw new Error("New Testing key receipt could not be verified.");
      // A verified rotation atomically revokes the previous key. Show that
      // exact status, but leave its authoritative timestamp to the reread.
      setConfirmed({ basis: inventory, rows: [row, ...rows],
        revokedIds: action === "rotate" && prior ? [prior.id] : [] });
      refresh();
      return { id: row.id, key: response.secret as string };
    } catch (reason) {
      if (alive.current && !controller.signal.aborted) {
        setBlocked(inventory);
        refresh();
        if ((reason as { status?: number })?.status === 401) window.location.assign("/login");
      }
      throw new Error("Testing key change could not be confirmed. Refresh the keys before retrying.");
    } finally {
      if (active.current === controller) active.current = null;
    }
  }

  const apiKeys = rows.map(row => ({
    id: row.id, name: row.name ?? "", prefix: "", last4: "", maskedKey: row.masked_key,
    scopes: row.scopes ?? [], createdAt: "", expiresAt: row.expires_at ?? null,
    expiryKnown: !!row.expires_at, standard: false,
    status: row.revoked_at || (confirmed?.basis === inventory && confirmed.revokedIds?.includes(row.id))
      ? "revoked" as const : "active" as const,
  }));
  return <div className="space-y-3">
    {!actorVerified && inventory && <p role="status" className="text-xs text-zinc-400">
      Testing keys can be read; verify your account identity before changing credentials.
    </p>}
    {actorVerified && inventory && (!roleAllows || !inventory.can_manage_keys) && <p className="text-xs text-zinc-400">
      You can view Testing keys. Only an authorized workspace owner or admin can manage them.
    </p>}
    {error && <div role="status" className="text-xs text-zinc-400">
      {inventory && "Testing key inventory could not be refreshed. "}<button type="button" className="text-indigo-300 underline" onClick={refresh}>Retry keys</button>
    </div>}
    {refreshing && !error && <p role="status" className="text-xs text-zinc-400">Refreshing Testing keys…</p>}
    <ApiKeysSection key={scope.workspace+":"+scope.project+":"+actor+":"+(authority?"verified":"read-only")}
      environment="Testing" projectId={scope.project} apiKeys={apiKeys} setApiKeys={()=>{}}
      live={{
        inventoryState: inventory ? undefined : loading ? "loading" : "unavailable",
        scopeOptions, canManage, canCreate: canManage && scopeOptions.length > 0, canDelete: canManage,
        canEdit: false, mutate,
      }} />
  </div>;
}
