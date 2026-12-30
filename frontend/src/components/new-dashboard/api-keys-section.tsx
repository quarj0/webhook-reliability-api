"use client";

import {
  useState,
  useRef,
  useEffect,
  type FormEvent,
  type Dispatch,
  type SetStateAction,
} from "react";
import {
  Key,
  Plus,
  Copy,
  Check,
  RefreshCw,
  Ban,
  ShieldAlert,
  X,
  ChevronDown,
  Search,
  Trash2,
} from "lucide-react";
import { DashboardDate } from "../dashboard-date";
import { useCurrentTime } from "./use-current-time";

const AVAILABLE_SCOPES = [
  {
    id: "events:write",
    title: "Send webhook events",
    group: "Events & delivery",
    desc: "Submit outgoing events and fan-out deliveries.",
  },
  {
    id: "events:read",
    title: "Read events and delivery history",
    group: "Events & delivery",
    desc: "Read event and inbound-message history.",
  },
  {
    id: "events:replay",
    title: "Replay failed or historical events",
    group: "Events & delivery",
    desc: "Replay or redispatch eligible events.",
  },
  {
    id: "destinations:read",
    title: "View destinations",
    group: "Destinations",
    desc: "Read destination configuration.",
  },
  {
    id: "destinations:write",
    title: "Create and update destinations",
    group: "Destinations",
    desc: "Create or update destination configuration.",
  },
  {
    id: "sources:read",
    title: "View inbound sources",
    group: "Inbound sources",
    desc: "Read incoming source configuration.",
  },
  {
    id: "sources:write",
    title: "Create and update inbound sources",
    group: "Inbound sources",
    desc: "Create or update incoming source configuration.",
  },
  {
    id: "routes:read",
    title: "View routing rules",
    group: "Routing",
    desc: "Read routing rules and reference bindings.",
  },
  {
    id: "routes:write",
    title: "Manage routing rules and bindings",
    group: "Routing",
    desc: "Create or update routing rules and reference bindings.",
  },
  {
    id: "metrics:read",
    title: "View delivery and intake metrics",
    group: "Observability",
    desc: "Read delivery and ingestion metrics.",
  },
  {
    id: "alerts:read",
    title: "View alerts",
    group: "Alerts",
    desc: "Read project alert configuration and activity.",
  },
  {
    id: "alerts:write",
    title: "Manage alerts",
    group: "Alerts",
    desc: "Manage project alert configuration.",
  },
  {
    id: "usage:read",
    title: "View project and quota usage",
    group: "Project & quota",
    desc: "Read project and usage information.",
  },
] as const;
const FULL_ACCESS_TITLE = "Full project access";
const FULL_ACCESS_DESCRIPTION =
  "Standard access within this project, subject to endpoint permissions and plan limits. No account or workspace administration.";
type Scope = string;
type ScopeOption = {
  id: Scope;
  desc: string;
  title?: string;
  group?: string;
  available?: boolean;
};
const scopeTitle = (
  id: Scope,
  options: readonly ScopeOption[] = AVAILABLE_SCOPES,
) =>
  options.find((scope) => scope.id === id)?.title ||
  AVAILABLE_SCOPES.find((scope) => scope.id === id)?.title ||
  id;
const scopeGroup = (scope: ScopeOption) =>
  scope.group ||
  AVAILABLE_SCOPES.find((option) => option.id === scope.id)?.group ||
  "";
type LiveKeyOptions = {
  scopeOptions?: ScopeOption[];
  canManage: boolean;
  canCreate: boolean;
  canEdit?: boolean;
  canDelete?: boolean;
  mutate: (
    action: "create" | "rotate" | "revoke" | "edit" | "delete",
    payload: {
      name?: string;
      expires_days?: number;
      key_id?: string;
      confirmation_name?: string;
      scopes?: Scope[];
    },
  ) => Promise<{ id: string; key: string } | null>;
};
type ApiKeyRecord = {
  id: string;
  name: string;
  prefix: string;
  last4: string;
  scopes: Scope[];
  createdAt: string;
  expiresAt: string | null;
  status: "active" | "revoked";
  rotatedAt?: string;
  maskedKey?: string;
  standard?: boolean;
  expiryKnown?: boolean;
};
type Secret = {
  id: string;
  label: string;
  fullKey: string;
  action: "created" | "rotated";
};
type Expiry = "30d" | "90d" | "365d" | "never" | "custom";
const DEFAULT_SCOPES: Scope[] = [];
const input =
  "w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-xs text-zinc-100";
const secondary =
  "inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs text-zinc-200 hover:bg-zinc-800 cursor-pointer";
const primary =
  "inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer";
const dateNow = () => new Date().toISOString().slice(0, 10);

function generateMockApiKey(environment: string) {
  const bytes = crypto.getRandomValues(new Uint8Array(24));
  const token = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join(
    "",
  );
  // Preview credentials are deliberately unusable as live credentials.
  const prefix = environment === "Production" ? "hs_preview_" : "hs_test_";
  return {
    fullKey: prefix + token,
    prefix: prefix + token.slice(0, 6) + "...",
    last4: token.slice(-4),
  };
}

// The list is searchable and bounded so the key dialog stays compact as scopes grow.
function ScopePicker({
  selected,
  onChange,
  fullAccess,
  onFullAccess,
  readOnly = false,
  options = AVAILABLE_SCOPES,
}: {
  selected: Scope[];
  onChange: Dispatch<SetStateAction<Scope[]>>;
  fullAccess: boolean;
  onFullAccess: (selected: boolean) => void;
  readOnly?: boolean;
  options?: readonly ScopeOption[];
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const root = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    search.current?.focus();
    const closeOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target))
        setOpen(false);
    };
    document.addEventListener("pointerdown", closeOutside);
    return () => document.removeEventListener("pointerdown", closeOutside);
  }, [open]);
  const normalized = query.trim().toLowerCase();
  const filtered = options.filter((scope) =>
    [scope.id, scopeTitle(scope.id, options), scopeGroup(scope), scope.desc]
      .join(" ")
      .toLowerCase()
      .includes(normalized),
  );
  const showFull = [FULL_ACCESS_TITLE, FULL_ACCESS_DESCRIPTION]
    .join(" ")
    .toLowerCase()
    .includes(normalized);
  return (
    <div
      ref={root}
      className="space-y-2"
      onKeyDown={(event) => {
        if (event.key === "Escape" && open) {
          event.preventDefault();
          event.stopPropagation();
          setOpen(false);
          trigger.current?.focus();
        }
      }}
    >
      <label id="scope-picker-label" className="block text-xs text-zinc-400">
        Permissions (Scopes)
      </label>
      <button
        type="button"
        ref={trigger}
        aria-labelledby="scope-picker-label scope-picker-summary"
        aria-expanded={open}
        aria-controls="scope-picker-options"
        className={input + " flex items-center justify-between gap-2 text-left"}
        onClick={() => {
          setQuery("");
          setOpen((value) => !value);
        }}
      >
        <span id="scope-picker-summary">
          {fullAccess
            ? FULL_ACCESS_TITLE
            : selected.length
              ? selected.length +
                " permission" +
                (selected.length === 1 ? "" : "s") +
                " selected"
              : "Select permissions"}
        </span>
        <ChevronDown
          className={
            "w-4 h-4 shrink-0 text-zinc-400 transition-transform " +
            (open ? "rotate-180" : "")
          }
        />
      </button>
      {selected.length > 0 && (
        <div className="flex flex-wrap gap-1.5 max-h-20 overflow-y-auto">
          {selected.map((scope) => (
            <button
              type="button"
              key={scope}
              aria-label={"Remove " + scope}
              disabled={readOnly}
              onClick={() =>
                onChange((prev) => prev.filter((id) => id !== scope))
              }
              className="inline-flex items-center gap-1.5 rounded-md bg-indigo-500/10 border border-indigo-500/20 px-2 py-1 text-[11px] font-mono text-indigo-200 hover:bg-indigo-500/20"
            >
              <span title={scope}>{scopeTitle(scope, options)}</span>
              <X className="w-3 h-3" />
            </button>
          ))}
        </div>
      )}
      {open && (
        <div
          id="scope-picker-options"
          className="rounded-lg border border-zinc-700 bg-[#111113] shadow-xl overflow-hidden"
        >
          <div className="flex items-center gap-2 p-2 border-b border-zinc-800">
            <Search className="w-4 h-4 shrink-0 text-zinc-500" />
            <input
              ref={search}
              aria-label="Search permissions"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") event.preventDefault();
              }}
              placeholder="Search permissions…"
              className="w-full min-w-0 bg-transparent px-1 py-1 text-xs text-zinc-100 outline-none"
            />
          </div>
          {showFull && (
            <label className="flex items-start gap-3 border-b border-zinc-800 px-3 py-2.5">
              <input
                type="checkbox"
                disabled={readOnly}
                checked={fullAccess}
                className="mt-0.5 accent-indigo-600"
                onChange={(event) => {
                  onFullAccess(event.target.checked);
                  if (event.target.checked) onChange([]);
                }}
              />
              <span className="min-w-0 text-xs">
                <span className="block font-medium text-zinc-100">
                  {FULL_ACCESS_TITLE}
                </span>
                <span className="text-zinc-400">{FULL_ACCESS_DESCRIPTION}</span>
              </span>
            </label>
          )}
          <div
            role="group"
            aria-label="Available permissions"
            className="max-h-48 overflow-y-auto p-1"
          >
            {readOnly && (
              <p className="px-2.5 py-1 text-xs text-zinc-500">
                Individual permissions — not available for live issuance
              </p>
            )}
            {filtered.map((scope) => (
              <label
                key={scope.id}
                className={
                  "flex cursor-pointer items-start gap-3 rounded-md px-2.5 py-2 hover:bg-zinc-800/60 " +
                  (selected.includes(scope.id) ? "bg-indigo-500/10" : "")
                }
              >
                <input
                  type="checkbox"
                  disabled={readOnly || scope.available === false}
                  className="mt-0.5 accent-indigo-600"
                  checked={selected.includes(scope.id)}
                  onChange={() => {
                    onFullAccess(false);
                    onChange((prev) =>
                      prev.includes(scope.id)
                        ? prev.filter((id) => id !== scope.id)
                        : [...prev, scope.id],
                    );
                  }}
                />
                <span className="min-w-0 text-xs">
                  <span className="block font-medium text-zinc-100">
                    {scopeTitle(scope.id, options)}
                  </span>
                  <span className="block font-mono text-[10px] text-zinc-500">
                    {scope.id}
                    {scopeGroup(scope) ? ` · ${scopeGroup(scope)}` : ""}
                    {readOnly || scope.available === false
                      ? " · Unavailable"
                      : ""}
                  </span>
                  <span className="text-zinc-400">{scope.desc}</span>
                </span>
              </label>
            ))}
            {filtered.length === 0 && (
              <p className="p-3 text-xs text-zinc-500">No permissions found.</p>
            )}
          </div>
          <div className="flex items-center justify-between border-t border-zinc-800 p-2">
            <button
              type="button"
              className="text-xs text-zinc-400 hover:text-zinc-100"
              disabled={readOnly}
              onClick={() => {
                onFullAccess(false);
                onChange([]);
              }}
            >
              Clear selection
            </button>
            <button
              type="button"
              className="text-xs text-indigo-300 hover:text-indigo-100"
              onClick={() => {
                setOpen(false);
                trigger.current?.focus();
              }}
            >
              Done
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export function ApiKeysSection({
  environment,
  projectId,
  apiKeys,
  setApiKeys,
  live,
}: {
  environment: "Production" | "Testing";
  projectId: string;
  apiKeys: ApiKeyRecord[];
  setApiKeys: Dispatch<SetStateAction<ApiKeyRecord[]>>;
  live?: LiveKeyOptions;
}) {
  const now = useCurrentTime();
  const [revealedSecret, setRevealedSecret] = useState<Secret | null>(null);
  const [copied, setCopied] = useState(false);
  const [isCreateOpen, setIsCreateOpen] = useState(false);
  const [keyName, setKeyName] = useState("");
  const [selectedScopes, setSelectedScopes] = useState<Scope[]>(DEFAULT_SCOPES);
  const [fullAccess, setFullAccess] = useState(false);
  const [expiryOption, setExpiryOption] = useState<Expiry>("90d");
  const [customExpiry, setCustomExpiry] = useState("");
  const [error, setError] = useState("");
  const pendingLock = useRef(new Set<string>());
  const [pending, setPending] = useState<ReadonlySet<string>>(() => new Set());
  const hold = (id: string) => {
    if (pendingLock.current.has(id)) return false;
    pendingLock.current.add(id);
    setPending(new Set(pendingLock.current));
    return true;
  };
  const release = (id: string) => {
    pendingLock.current.delete(id);
    setPending(new Set(pendingLock.current));
  };
  const [confirmation, setConfirmation] = useState<{
    action: "rotate" | "revoke" | "delete";
    key: ApiKeyRecord;
  } | null>(null);
  const [deleteName, setDeleteName] = useState("");
  const dismiss = () => {
    setRevealedSecret(null);
    setCopied(false);
    setError("");
  };
  const availableScopes =
    live?.scopeOptions
      ?.filter((scope) => scope.available === true)
      .map((scope) => scope.id) ?? [];
  const canSelectScopes = !!live && availableScopes.length > 0;
  const allowedSelection =
    selectedScopes.length > 0 &&
    selectedScopes.every((scope) => availableScopes.includes(scope));
  const canRotate = (key: ApiKeyRecord) =>
    !live ||
    key.standard === true ||
    (key.standard === false &&
      key.scopes.length > 0 &&
      key.scopes.every((scope) => availableScopes.includes(scope)));
  async function create(e: FormEvent) {
    e.preventDefault();
    if (
      !projectId ||
      !keyName.trim() ||
      pendingLock.current.has("create") ||
      (live
        ? !live.canCreate || (!fullAccess && !allowedSelection)
        : !fullAccess && !selectedScopes.length)
    )
      return;
    let expiresAt: string | null = null;
    if (expiryOption === "custom") {
      if (!customExpiry || customExpiry <= dateNow()) {
        setError("Choose a future expiration date.");
        return;
      }
      expiresAt = customExpiry;
    } else if (expiryOption !== "never") {
      const d = new Date();
      d.setUTCDate(d.getUTCDate() + Number.parseInt(expiryOption));
      expiresAt = d.toISOString().slice(0, 10);
    }
    if (live) {
      if (
        (!fullAccess && !allowedSelection) ||
        (fullAccess && selectedScopes.length)
      ) {
        setError(
          "Choose available event permissions or explicitly choose full access.",
        );
        return;
      }
      const days =
        expiryOption === "custom"
          ? Math.ceil(
              (Date.parse(customExpiry) - Date.parse(dateNow())) / 86400000,
            )
          : Number.parseInt(expiryOption);
      if (!Number.isInteger(days) || days < 1 || days > 3650) {
        setError("Choose an expiration between 1 and 3650 days.");
        return;
      }
      if (!hold("create")) return;
      setError("");
      try {
        const result = await live.mutate("create", {
          name: keyName.trim(),
          expires_days: days,
          ...(fullAccess ? {} : { scopes: [...selectedScopes].sort() }),
        });
        if (!result) throw new Error("No issued credential was returned.");
        setRevealedSecret({
          id: result.id,
          label: keyName.trim(),
          fullKey: result.key,
          action: "created",
        });
        setCopied(false);
        setIsCreateOpen(false);
        setKeyName("");
      } catch (error) {
        setError(
          error instanceof Error ? error.message : "Could not create key.",
        );
      } finally {
        release("create");
      }
      return;
    }
    const { fullKey, prefix, last4 } = generateMockApiKey(environment);
    const record: ApiKeyRecord = {
      id: crypto.randomUUID(),
      name: keyName.trim(),
      prefix,
      last4,
      scopes: fullAccess ? [] : [...selectedScopes],
      standard: fullAccess,
      createdAt: dateNow(),
      expiresAt,
      status: "active",
    };
    setApiKeys((prev) => [record, ...prev]);
    setRevealedSecret({
      id: record.id,
      label: record.name,
      fullKey,
      action: "created",
    });
    setCopied(false);
    setError("");
    setIsCreateOpen(false);
    setKeyName("");
    setSelectedScopes(DEFAULT_SCOPES);
    setFullAccess(false);
    setExpiryOption("90d");
    setCustomExpiry("");
  }
  async function confirm() {
    if (!confirmation || pendingLock.current.has(confirmation.key.id)) return;
    const { key, action } = confirmation;
    if (!apiKeys.some((row) => row.id === key.id && row.name === key.name)) return;
    if (action === "delete" ? deleteName !== key.name : key.status !== "active") return;
    if (live) {
      if (!live.canManage || (action === "delete" && !live.canDelete) || (action === "rotate" && !canRotate(key))) return;
      if (!hold(key.id)) return;
      setError("");
      try {
        const result = await live.mutate(action, { key_id: key.id, ...(action === "delete" ? { confirmation_name: deleteName } : {}) });
        if (action === "delete" && result !== null) throw new Error("Deletion could not be confirmed.");
        if (action === "rotate") {
          if (!result) throw new Error("No rotated credential was returned.");
          setRevealedSecret({
            id: result.id,
            label: key.name,
            fullKey: result.key,
            action: "rotated",
          });
          setCopied(false);
        } else if (revealedSecret?.id === key.id) dismiss();
        setConfirmation(null);
      } catch (error) {
        setError(
          error instanceof Error ? error.message : "Could not update key.",
        );
      } finally {
        release(key.id);
      }
      return;
    }
    if (action === "rotate") {
      const { fullKey, prefix, last4 } = generateMockApiKey(environment);
      setApiKeys((prev) =>
        prev.map((k) =>
          k.id === key.id ? { ...k, prefix, last4, rotatedAt: dateNow() } : k,
        ),
      );
      setRevealedSecret({
        id: key.id,
        label: key.name,
        fullKey,
        action: "rotated",
      });
      setCopied(false);
      setError("");
    } else if (action === "delete") {
      setApiKeys((prev) => prev.filter((k) => k.id !== key.id));
      if (revealedSecret?.id === key.id) dismiss();
    } else {
      setApiKeys((prev) =>
        prev.map((k) => (k.id === key.id ? { ...k, status: "revoked" } : k)),
      );
      if (revealedSecret?.id === key.id) dismiss();
    }
    setConfirmation(null);
  }
  async function copy() {
    if (!revealedSecret) return;
    try {
      await navigator.clipboard.writeText(revealedSecret.fullKey);
      setCopied(true);
      setError("");
    } catch {
      setError("Clipboard unavailable. Select and copy the secret manually.");
    }
  }
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-sm font-semibold text-zinc-100">
            Scoped Project API Keys
          </h2>
          <p className="mt-1 text-xs text-zinc-400">
            Manage project keys for {environment}. Secrets are displayed once.
            {!live && " Preview credentials do not authenticate live requests."}
          </p>
        </div>
        <button
          type="button"
          className={primary}
          disabled={pending.has("create") || (live ? !live.canCreate : false)}
          onClick={() => {
            dismiss();
            setKeyName("");
            setSelectedScopes(DEFAULT_SCOPES);
            setFullAccess(!!live && !canSelectScopes);
            setExpiryOption("90d");
            setCustomExpiry("");
            setIsCreateOpen(true);
          }}
        >
          <Plus className="w-4 h-4" /> Create API Key
        </button>
      </div>
      {revealedSecret && (
        <div
          role="status"
          className="p-4 rounded-xl bg-amber-500/10 border border-amber-500/35 flex items-start gap-3"
        >
          <ShieldAlert className="w-5 h-5 text-amber-300 shrink-0" />
          <div className="min-w-0 flex-1 space-y-2">
            <p className="text-sm font-semibold text-amber-200">
              Copy your{" "}
              {revealedSecret.action === "rotated" ? "rotated" : "new"} API key
              for &quot;{revealedSecret.label}&quot; now
            </p>
            <p className="text-xs text-amber-300">
              This secret will never be displayed again after dismissal or
              leaving this section.
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <code
                data-testid="one-time-api-key"
                className="min-w-0 break-all select-all font-mono text-xs text-zinc-100 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2"
              >
                {revealedSecret.fullKey}
              </code>
              <button type="button" onClick={copy} className={secondary}>
                {copied ? (
                  <Check className="w-3.5 h-3.5" />
                ) : (
                  <Copy className="w-3.5 h-3.5" />
                )}
                {copied ? "Copied" : "Copy Secret"}
              </button>
            </div>
            {error && (
              <p role="alert" className="text-xs text-rose-300">
                {error}
              </p>
            )}
          </div>
          <button
            type="button"
            aria-label="Dismiss secret banner"
            onClick={dismiss}
            className="p-1 text-zinc-400 hover:text-zinc-100"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}
      <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-x-auto">
        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="bg-[#0c0c0e] border-b border-zinc-800 text-[11px] font-mono uppercase text-zinc-500">
              {[
                "Name & Token",
                "Scopes",
                "Expiration",
                "Status",
                "Actions",
              ].map((h) => (
                <th className="px-4 py-3 whitespace-nowrap" key={h}>
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-zinc-800/70 text-xs">
            {apiKeys.map((k) => {
              const expired =
                k.expiresAt !== null &&
                (live
                  ? Date.parse(k.expiresAt) <= now
                  : k.expiresAt < dateNow());
              const status =
                k.status === "revoked"
                  ? "Revoked"
                  : expired
                    ? "Expired"
                    : "Active";
              return (
                <tr key={k.id}>
                  <td className="px-4 py-3">
                    <div className="flex items-center gap-2 font-medium text-zinc-100">
                      <Key className="w-3.5 h-3.5 text-zinc-500" />
                      {k.name}
                      <button type="button" aria-label={"Delete API key " + k.name} title="Delete API key" disabled={pending.has(k.id) || (!!live && (!live.canManage || !live.canDelete))} className="rounded p-1 text-zinc-400 hover:text-rose-300 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-400 disabled:opacity-40" onClick={() => { setError(""); setDeleteName(""); setConfirmation({action:"delete",key:k}); }}><Trash2 aria-hidden="true" className="w-3.5 h-3.5" /></button>
                    </div>
                    <div className="font-mono text-zinc-500 text-[11px] mt-1">
                      {live ? (
                        k.maskedKey
                      ) : (
                        <>
                          {k.prefix}••••{k.last4}
                        </>
                      )}
                    </div>
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex flex-wrap gap-1.5">
                      {k.standard === true && <span>{FULL_ACCESS_TITLE}</span>}
                      {live && k.standard === undefined && (
                        <span>Not reported</span>
                      )}
                      {k.scopes.map((scope) => (
                        <span
                          key={scope}
                          title={scope}
                          className="bg-indigo-500/10 text-indigo-300 px-2 py-1 rounded text-[11px]"
                        >
                          {scopeTitle(scope, live?.scopeOptions)}
                        </span>
                      ))}
                    </div>
                  </td>
                  <td className="px-4 py-3 text-zinc-400 whitespace-nowrap">
                    {live && k.expiryKnown === false
                      ? "Not reported"
                      : k.expiresAt === null ? "No expiration" : <DashboardDate value={k.expiresAt} fallback="Not reported" />}
                  </td>
                  <td className="px-4 py-3">
                    <span
                      className={
                        status === "Active"
                          ? "text-emerald-300"
                          : "text-rose-300"
                      }
                    >
                      {status}
                    </span>
                  </td>
                  <td className="px-4 py-3">
                    {status === "Active" ? (
                      <div className="flex gap-2">
                        <button
                          type="button"
                          className={secondary}
                          disabled={
                            pending.has(k.id) ||
                            (live ? !live.canManage || !canRotate(k) : false)
                          }
                          onClick={() => {
                            setError("");
                            setConfirmation({ action: "rotate", key: k });
                          }}
                        >
                          <RefreshCw className="w-3.5 h-3.5" />
                          Rotate
                        </button>
                        <button
                          type="button"
                          className={secondary + " text-rose-300"}
                          disabled={pending.has(k.id) || (live ? !live.canManage : false)}
                          onClick={() => {
                            setError("");
                            setConfirmation({ action: "revoke", key: k });
                          }}
                        >
                          <Ban className="w-3.5 h-3.5" />
                          Revoke
                        </button>
                      </div>
                    ) : (
                      <span className="text-zinc-500">Deactivated</span>
                    )}
                  </td>
                </tr>
              );
            })}
            {!apiKeys.length && (
              <tr>
                <td colSpan={5} className="py-10 text-center text-zinc-500">
                  No API keys in this environment yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {isCreateOpen && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <form
            role="dialog"
            aria-modal="true"
            aria-label="Create Scoped API Key"
            onSubmit={create}
            className="w-full max-w-lg max-h-[90vh] overflow-y-auto rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-5"
          >
            <div className="flex justify-between items-center">
              <h3 className="text-sm font-semibold text-zinc-100">
                Create Scoped API Key
              </h3>
              <button
                type="button"
                aria-label="Close create key"
                disabled={pending.has("create")}
                onClick={() => setIsCreateOpen(false)}
              >
                <X className="w-4 h-4 text-zinc-400" />
              </button>
            </div>
            <label className="block text-xs text-zinc-400 space-y-1">
              <span>Key Name</span>
              <input
                className={input}
                required
                maxLength={100}
                value={keyName}
                onChange={(e) => setKeyName(e.target.value)}
                placeholder="e.g., Billing Service Ingestion"
              />
            </label>
            <ScopePicker
              selected={selectedScopes}
              onChange={setSelectedScopes}
              fullAccess={fullAccess}
              onFullAccess={setFullAccess}
              readOnly={!!live && !canSelectScopes}
              options={live ? (live.scopeOptions ?? []) : undefined}
            />
            {live && (
              <p className="text-xs text-zinc-400">
                {canSelectScopes
                  ? "Only advertised event permissions are available for scoped issuance. Scoped keys become usable after the target configuration sync; revocation or rotation can take up to the short two-minute projection lease."
                  : "This creates a full-access project key. Restricted permissions are not available for live issuance yet."}
              </p>
            )}
            <label className="block space-y-1 text-xs text-zinc-400">
              <span>Expiration</span>
              <select
                aria-label="Expiration"
                className={input}
                value={expiryOption}
                onChange={(e) => setExpiryOption(e.target.value as Expiry)}
              >
                <option value="30d">30 days</option>
                <option value="90d">90 days (Recommended)</option>
                <option value="365d">1 year</option>
                <option value="custom">Custom date</option>
                <option value="never" disabled={!!live}>
                  No expiration
                </option>
              </select>
            </label>
            {expiryOption === "custom" && (
              <label className="block space-y-1 text-xs text-zinc-400">
                <span>Custom expiration date</span>
                <input
                  className={input}
                  type="date"
                  required
                  min={dateNow()}
                  value={customExpiry}
                  onChange={(e) => setCustomExpiry(e.target.value)}
                />
              </label>
            )}
            {error && (
              <p role="alert" className="text-xs text-rose-300">
                {error}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <button
                type="button"
                className={secondary}
                disabled={pending.has("create")}
                onClick={() => setIsCreateOpen(false)}
              >
                Cancel
              </button>
              <button
                type="submit"
                className={primary}
                disabled={
                  pending.has("create") ||
                  !keyName.trim() ||
                  (live
                    ? !live.canCreate || (!fullAccess && !allowedSelection)
                    : !fullAccess && !selectedScopes.length)
                }
              >
                Generate Secret Key
              </button>
            </div>
          </form>
        </div>
      )}
      {confirmation && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <div
            role="dialog"
            aria-modal="true"
            aria-label={
              confirmation.action === "rotate"
                ? "Rotate API key"
                : confirmation.action === "delete" ? "Delete API key" : "Revoke API key"
            }
            className="w-full max-w-md rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"
          >
            <h3 className="text-sm font-semibold text-zinc-100">
              {confirmation.action === "rotate" ? "Rotate" : confirmation.action === "delete" ? "Delete" : "Revoke"} &quot;
              {confirmation.key.name}&quot;?
            </h3>
            <p className="text-xs text-zinc-400">
              {confirmation.action === "delete" ? (live ? "Permanently remove this credential from the project. Applications using an active key will lose access; delivery history and audit records are retained." : "Remove this preview key from this project. No live services are affected.") : live
                ? confirmation.action === "rotate"
                  ? "Rotate this live credential. The old key may stop working immediately."
                  : "Revoke this live credential. Applications using it will lose access."
                : (confirmation.action === "rotate"
                    ? "Replace the old preview credential and show a new one-time secret."
                    : "Permanently deactivate this preview key.") +
                  " No live services are affected."}
            </p>
            {confirmation.action === "delete" && <label className="block text-xs text-zinc-400 space-y-1"><span>Type the key name to confirm deletion</span><input autoFocus aria-label="Confirm API key name" value={deleteName} onChange={e=>setDeleteName(e.target.value)} className={input} disabled={pending.has(confirmation.key.id)}/></label>}
            {error && (
              <p role="alert" className="text-xs text-rose-300">
                {error}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <button
                type="button"
                disabled={pending.has(confirmation.key.id)}
                className={secondary}
                onClick={() => setConfirmation(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className={
                  confirmation.action !== "rotate"
                    ? "rounded-lg bg-rose-600 px-3 py-2 text-xs text-white"
                    : primary
                }
                disabled={pending.has(confirmation.key.id) || (confirmation.action === "delete" && (deleteName !== confirmation.key.name || (!!live && (!live.canManage || !live.canDelete))))}
                onClick={confirm}
              >
                {confirmation.action === "rotate"
                  ? "Confirm Rotation"
                  : confirmation.action === "delete" ? "Confirm Deletion" : "Confirm Revocation"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
