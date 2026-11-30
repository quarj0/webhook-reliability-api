"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import toast from "react-hot-toast";
import { SupportNewProject } from "@/components/support-new-project";
import { SupportUserActions } from "@/components/support-user-actions";
import { OneTimeSecretModal } from "@/components/one-time-secret-modal";

type Source = {
  id: string;
  name: string;
  provider: string;
  routing: string;
  reference_path: string;
  is_active: boolean;
  signing_configured: boolean;
};
type Route = {
  id: string;
  source: string;
  endpoint: string;
  event_pattern: string;
  match_path: string;
  match_value: string;
  is_active: boolean;
};
type Destination = {
  id: string;
  name: string;
  url: string;
  is_active: boolean;
  signing_configured: boolean;
};
type EventSummary = {
  id: string;
  status: string;
  attempts: number;
  http_status: number | null;
  duration_ms: number | null;
  hint?: string;
};
export type Snapshot = {
  project: { id: string; name: string; is_active: boolean; slug: string };
  role?: string;
  workspace?: { id: string; name: string };
  available_actions?: string[];
  usage?: {
    period_start: string;
    events_accepted: number;
    allowance_type: string;
    events_remaining: number | null;
    event_quota: number | null;
    flex_credits_remaining: number | null;
    effective_plan: string;
  };
  contracts?: {
    destination_id: string;
    payload_format: string;
    field_map: Record<string, unknown>;
  }[];
  team?: {
    members: { id: string; email: string; role: string }[];
    invitations: { id: string; email: string; role: string }[];
  } | null;
  alerts?: { enabled: boolean } | null;
  subscription: { plan_code: string; provider: string; status: string } | null;
  api_keys: {
    id: string;
    name: string;
    masked_key: string;
    is_active: boolean;
    revoked_at: string | null;
    expires_at: string | null;
  }[];
  billing: {
    records: {
      reference: string;
      plan_code: string;
      amount_minor: number;
      currency: string;
      status: string;
    }[];
  } | null;
  sources: Source[];
  routes: Route[];
  destinations: Destination[];
  activity: EventSummary[];
};
type FormValues = {
  name: string;
  url: string;
  destination_id: string;
  source_id: string;
  route_id: string;
  provider: string;
  routing: string;
  reference_path: string;
  signing_secret: string;
  default_destination: string;
  match_path: string;
  match_value: string;
  is_active: string;
  source: string;
  endpoint: string;
  event_pattern: string;
};
type Action =
  | "source.create"
  | "source.update"
  | "source.delete"
  | "route.create"
  | "route.update"
  | "route.delete"
  | "destination.create"
  | "destination.update"
  | "destination.delete"
  | "project.update";

const ACTIONS: { value: Action; title: string }[] = [
  { value: "project.update", title: "Rename project" },
  { value: "source.create", title: "Create incoming connection" },
  { value: "source.update", title: "Update or disable connection" },
  { value: "source.delete", title: "Delete unused connection" },
  { value: "route.create", title: "Create incoming event route" },
  { value: "route.update", title: "Update incoming event route" },
  { value: "route.delete", title: "Delete event route" },
  { value: "destination.create", title: "Create destination" },
  {
    value: "destination.update",
    title: "Update destination URL, name or status",
  },
  { value: "destination.delete", title: "Delete unused destination" },
];
const initial: FormValues = {
  name: "",
  url: "",
  destination_id: "",
  source_id: "",
  route_id: "",
  provider: "custom",
  routing: "rules",
  reference_path: "",
  signing_secret: "",
  default_destination: "",
  is_active: "true",
  source: "",
  endpoint: "",
  event_pattern: "*",
  match_path: "",
  match_value: "",
};

function payloadFor(
  action: Action,
  form: FormValues,
  snapshot: Snapshot | null,
): Record<string, unknown> {
  const source = snapshot?.sources.find((item) => item.id === form.source_id);
  const route = snapshot?.routes.find((item) => item.id === form.route_id);
  const destination = snapshot?.destinations.find(
    (item) => item.id === form.destination_id,
  );
  if (action === "project.update") {
    if (!snapshot?.project) throw new Error("Project details are unavailable.");
    return { name: form.name, expected_name: snapshot.project.name };
  }
  if (action === "source.create")
    return {
      name: form.name,
      provider: form.provider,
      routing: form.routing,
      reference_path: form.reference_path,
      signing_secret: form.signing_secret,
      ...(form.routing === "rules" && form.default_destination
        ? { default_destination: form.default_destination }
        : {}),
    };
  if (action === "source.update") {
    if (!source) throw new Error("Select an incoming connection.");
    return {
      source_id: source.id,
      name: form.name,
      is_active: form.is_active === "true",
      reference_path: form.reference_path,
      expected_name: source.name,
      expected_is_active: source.is_active,
      expected_reference_path: source.reference_path || "",
    };
  }
  if (action === "source.delete") return { source_id: form.source_id };
  if (action === "route.create")
    return {
      source: form.source,
      endpoint: form.endpoint,
      event_pattern: form.event_pattern,
      match_path: form.match_path,
      match_value: form.match_value,
    };
  if (action === "route.update") {
    if (!route) throw new Error("Select a route.");
    return {
      route_id: route.id,
      endpoint: form.endpoint,
      event_pattern: form.event_pattern,
      match_path: form.match_path,
      match_value: form.match_value,
      is_active: form.is_active === "true",
      expected_endpoint: route.endpoint,
      expected_event_pattern: route.event_pattern,
      expected_is_active: route.is_active,
      expected_match_path: route.match_path || "",
      expected_match_value: route.match_value || "",
    };
  }
  if (action === "route.delete") return { route_id: form.route_id };
  if (action === "destination.create")
    return { name: form.name, url: form.url };
  if (!destination) throw new Error("Select a destination.");
  const expected = {
    destination_id: destination.id,
    expected_name: destination.name,
    expected_url: destination.url,
    expected_is_active: destination.is_active,
  };
  if (action === "destination.delete") return expected;
  return {
    ...expected,
    name: form.name,
    url: form.url,
    is_active: form.is_active === "true",
  };
}

function suggestNetHost(currentUrl: string, swapDomain: boolean): string {
  if (!swapDomain) return currentUrl;
  try {
    const url = new URL(currentUrl);
    if (!url.hostname.toLowerCase().endsWith(".com")) return currentUrl;
    url.hostname = url.hostname.slice(0, -4) + ".net";
    return url.toString();
  } catch {
    return currentUrl;
  }
}

async function readJSON(response: Response): Promise<Record<string, unknown>> {
  return (await response.json()) as Record<string, unknown>;
}

function keyState(key: Snapshot["api_keys"][number]): string {
  if (key.revoked_at) return "Revoked";
  if (!key.is_active) return "Inactive";
  if (key.expires_at && Date.parse(key.expires_at) <= Date.now())
    return "Expired";
  return "Active";
}

function showAmount(amountMinor: number, currency: string): string {
  try {
    const formatter = new Intl.NumberFormat("en", {
      style: "currency",
      currency,
    });
    const fractionDigits =
      formatter.resolvedOptions().maximumFractionDigits ?? 2;
    return formatter.format(amountMinor / 10 ** fractionDigits);
  } catch {
    return currency + " " + amountMinor + " minor units";
  }
}

export function SupportProjectActions({
  projectId,
  onBack,
  initialAction = "source.create",
  suggestNetFromCom = false,
  onCredentialGuardChange,
}: {
  projectId: string;
  onBack: () => void;
  initialAction?: Action;
  suggestNetFromCom?: boolean;
  onCredentialGuardChange?: (locked: boolean) => void;
}) {
  const [creatingProject, setCreatingProject] = useState(false);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [action, setAction] = useState<Action>(initialAction);
  const [form, setForm] = useState<FormValues>(initial);
  const [approval, setApproval] = useState<string | null>(null);
  const [preview, setPreview] = useState<Record<string, unknown> | null>(null);
  const [approvedPayload, setApprovedPayload] = useState<Record<
    string,
    unknown
  > | null>(null);
  const [oneTimeSecret, setOneTimeSecret] = useState("");
  const [result, setResult] = useState("");

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      const response = await fetch(
        "/api/support/project-actions?project_id=" +
          encodeURIComponent(projectId),
        { cache: "no-store" },
      );
      const body = await readJSON(response);
      if (!response.ok)
        throw new Error(String(body.detail || "Could not read project data."));
      const next = body as unknown as Snapshot;
      setSnapshot(next);
      setAction((current) =>
        next.available_actions && !next.available_actions.includes(current)
          ? (ACTIONS.find((item) =>
              next.available_actions?.includes(item.value),
            )?.value ?? current)
          : current,
      );
      const active = next.destinations.filter((item) => item.is_active);
      // A refreshed snapshot may differ from the values the user started
      // editing. Invalidate unfinished forms and approvals rather than
      // accidentally pairing stale input with fresh concurrency expectations.
      setForm({
        ...initial,
        default_destination: active.length === 1 ? active[0].id : "",
      });
      setApproval(null);
      setPreview(null);
      setApprovedPayload(null);
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : "Unable to load project.",
      );
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  // eslint-disable-next-line react-hooks/set-state-in-effect -- Refresh project data when the selected project changes.
  useEffect(() => {
    void reload();
  }, [reload]);

  function field(key: keyof FormValues, value: string) {
    setForm((current) => ({ ...current, [key]: value }));
    setApproval(null);
    setPreview(null);
    setApprovedPayload(null);
    setResult("");
    setOneTimeSecret("");
  }

  function choose(value: Action) {
    setAction(value);
    const active =
      snapshot?.destinations.filter((item) => item.is_active) ?? [];
    setForm(
      value === "project.update"
        ? { ...initial, name: snapshot?.project?.name || "" }
        : value === "source.create" && active.length === 1
          ? { ...initial, default_destination: active[0].id }
          : initial,
    );
    setApproval(null);
    setApprovedPayload(null);
    setPreview(null);
    setResult("");
    setOneTimeSecret("");
  }

  async function requestPreview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setApproval(null);
    setPreview(null);
    setApprovedPayload(null);
    setOneTimeSecret("");
    setResult("");
    try {
      const payload = payloadFor(action, form, snapshot);
      const response = await fetch("/api/support/project-actions/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ project_id: projectId, action, payload }),
      });
      const data = await readJSON(response);
      if (!response.ok)
        throw new Error(String(data.detail || "Could not preview action."));
      setApprovedPayload(payload);
      setApproval(String(data.approval_id));
      setPreview(data.preview as Record<string, unknown>);
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : "Could not preview action.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function confirm() {
    if (!approval || !approvedPayload) return;
    onCredentialGuardChange?.(true);
    setBusy(true);
    let retainGuardForSecret = false;
    try {
      const response = await fetch("/api/support/project-actions/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          project_id: projectId,
          action,
          payload: approvedPayload,
          approval_id: approval,
        }),
      });
      const data = await readJSON(response);
      if (!response.ok)
        throw new Error(String(data.detail || "Could not complete action."));
      const outcome = (data.result || {}) as Record<string, unknown>;
      const nextSecret =
        typeof outcome.one_time_secret === "string"
          ? outcome.one_time_secret
          : "";
      retainGuardForSecret = Boolean(nextSecret);
      setOneTimeSecret(nextSecret);
      setResult("Action completed.");
      setApproval(null);
      setPreview(null);
      setApprovedPayload(null);
      setForm(initial);
      toast.success("Project action completed.");
      await reload();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Action failed.");
    } finally {
      setBusy(false);
      if (!retainGuardForSecret) onCredentialGuardChange?.(false);
    }
  }

  const source = snapshot?.sources.find((item) => item.id === form.source_id);
  if (creatingProject)
    return (
      <SupportNewProject
        onGuardChange={onCredentialGuardChange}
        onBack={() => setCreatingProject(false)}
        onCreated={(id) => {
          window.location.assign("/dashboard/projects/" + id);
        }}
      />
    );
  return (
    <div className="hs-support-project-view">
      <button type="button" className="hs-support-back" onClick={onBack}>
        ← Back to chat
      </button>
      <h3>Project assistance</h3>
      <p>
        Review delivery status or request a change. Nothing is changed until you
        confirm.
      </p>
      <section
        aria-label="Project health"
        className="hs-support-project-health"
      >
        <div className="hs-support-project-head">
          <strong>Recent deliveries</strong>
          <button
            type="button"
            onClick={() => void reload()}
            disabled={loading}
          >
            Refresh
          </button>
        </div>
        {snapshot?.activity.length ? (
          <ul>
            {snapshot.activity.slice(0, 8).map((event) => (
              <li key={event.id}>
                <span>{event.status}</span>
                <span>HTTP {event.http_status ?? "—"}</span>
                <span>{event.attempts} attempts</span>
                <small>{event.id.slice(0, 8)}…</small>
                {event.hint && (
                  <p className="hs-support-diagnostic-hint">{event.hint}</p>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <p>No recent delivery records.</p>
        )}
      </section>
      <section
        className="hs-support-project-health"
        aria-label="Incoming connections"
      >
        <div className="hs-support-project-head">
          <strong>Incoming connections</strong>
          <small>{snapshot?.sources.length ?? 0} configured</small>
        </div>
        {snapshot?.sources.length ? (
          <ul>
            {snapshot.sources.slice(0, 12).map((connection) => (
              <li key={connection.id}>
                <strong>{connection.name}</strong>
                <span>{connection.provider}</span>
                <span>{connection.routing}</span>
                <span>{connection.is_active ? "Active" : "Disabled"}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p>No incoming connections configured.</p>
        )}
      </section>
      <section className="hs-support-project-health" aria-label="Destinations">
        <div className="hs-support-project-head">
          <strong>Destinations</strong>
          <small>{snapshot?.destinations.length ?? 0} configured</small>
        </div>
        {snapshot?.destinations.length ? (
          <ul>
            {snapshot.destinations.slice(0, 25).map((destination) => (
              <li key={destination.id}>
                <strong>{destination.name}</strong>
                <span>{destination.is_active ? "Active" : "Disabled"}</span>
                <small>{destination.url}</small>
              </li>
            ))}
          </ul>
        ) : (
          <p>No destinations configured.</p>
        )}
      </section>
      {snapshot?.available_actions?.includes("project.create") && (
        <button
          type="button"
          className="hs-support-primary"
          onClick={() => setCreatingProject(true)}
        >
          Create another project
        </button>
      )}
      {snapshot && (
        <SupportUserActions
          projectId={projectId}
          snapshot={snapshot}
          onComplete={reload}
          onGuardChange={onCredentialGuardChange}
        />
      )}
      <section
        className="hs-support-project-health"
        aria-label="Plan and API key metadata"
      >
        <div className="hs-support-project-head">
          <strong>Plan and API keys</strong>
          <small>Read only</small>
        </div>
        {snapshot?.subscription && (
          <p>
            {snapshot.subscription.plan_code} · {snapshot.subscription.status}
          </p>
        )}
        {snapshot?.usage && (
          <p>
            Current allowance: {snapshot.usage.effective_plan}
            {" · "}
            {snapshot.usage.allowance_type === "credits"
              ? `${snapshot.usage.flex_credits_remaining ?? 0} Flex credits remaining`
              : snapshot.usage.events_remaining === null
                ? "No configured monthly event cap"
                : `${snapshot.usage.events_remaining} of ${snapshot.usage.event_quota} event units remaining this month`}
            {" · "}
            {snapshot.usage.events_accepted} events accepted this month. Read
            only.
          </p>
        )}
        {snapshot?.api_keys?.length ? (
          <ul>
            {snapshot.api_keys.slice(0, 20).map((key) => (
              <li key={key.id}>
                <strong>{key.name}</strong>
                <span>{key.masked_key}</span>
                <span>{keyState(key)}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p>No project API keys found.</p>
        )}
      </section>
      {snapshot?.billing && (
        <section
          className="hs-support-project-health"
          aria-label="Billing history"
        >
          <div className="hs-support-project-head">
            <strong>Billing history</strong>
            <small>Read only</small>
          </div>
          {snapshot.billing.records.length ? (
            <ul>
              {snapshot.billing.records.map((record) => (
                <li key={record.reference}>
                  <strong>{record.plan_code}</strong>
                  <span>
                    {showAmount(record.amount_minor, record.currency)}
                  </span>
                  <span>{record.status}</span>
                  <small>{record.reference}</small>
                </li>
              ))}
            </ul>
          ) : (
            <p>No payment records found.</p>
          )}
        </section>
      )}
      {(!snapshot?.available_actions ||
        ACTIONS.some((item) =>
          snapshot.available_actions?.includes(item.value),
        )) && (
        <section className="hs-support-action-area">
          <h4>Project, connection and destination actions</h4>
          <label>
            Choose an action
            <select
              value={action}
              onChange={(e) => choose(e.target.value as Action)}
            >
              {ACTIONS.filter(
                (item) =>
                  !snapshot?.available_actions ||
                  snapshot.available_actions.includes(item.value),
              ).map((item) => (
                <option key={item.value} value={item.value}>
                  {item.title}
                </option>
              ))}
            </select>
          </label>
          <form onSubmit={requestPreview}>
            {action === "project.update" && (
              <label>
                Project name
                <input
                  required
                  maxLength={120}
                  value={form.name}
                  onChange={(e) => field("name", e.target.value)}
                />
              </label>
            )}
            {action === "source.create" && (
              <>
                <label>
                  Connection name
                  <input
                    required
                    maxLength={120}
                    value={form.name}
                    onChange={(e) => field("name", e.target.value)}
                  />
                </label>
                <label>
                  Provider
                  <select
                    value={form.provider}
                    onChange={(e) => field("provider", e.target.value)}
                  >
                    <option value="custom">Custom</option>
                    <option value="paystack">Paystack</option>
                    <option value="github">GitHub</option>
                    <option value="stripe">Stripe</option>
                  </select>
                </label>
                <label>
                  Routing method
                  <select
                    value={form.routing}
                    onChange={(e) => field("routing", e.target.value)}
                  >
                    <option value="rules">Event routes</option>
                    <option value="reference">Reference bindings</option>
                  </select>
                </label>
                {form.routing === "rules" && (
                  <label>
                    Default destination
                    <select
                      value={form.default_destination}
                      onChange={(e) =>
                        field("default_destination", e.target.value)
                      }
                    >
                      <option value="">
                        Configure routes later (no events delivered yet)
                      </option>
                      {snapshot?.destinations
                        .filter((d) => d.is_active)
                        .map((d) => (
                          <option key={d.id} value={d.id}>
                            {d.name}
                          </option>
                        ))}
                    </select>
                    <small>
                      Creating this connection will also route its incoming
                      events to the selected destination. Confirm the route in
                      the preview.
                    </small>
                  </label>
                )}
                {form.routing === "reference" && (
                  <label>
                    Reference field path
                    <input
                      value={form.reference_path}
                      maxLength={160}
                      onChange={(e) => field("reference_path", e.target.value)}
                    />
                  </label>
                )}
                {form.provider !== "custom" && (
                  <label>
                    Provider signing secret
                    <input
                      type="password"
                      autoComplete="off"
                      value={form.signing_secret}
                      maxLength={255}
                      required={form.provider !== "stripe"}
                      onChange={(e) => field("signing_secret", e.target.value)}
                    />
                    <small>
                      Sent only to the account API, never to AI chat.
                    </small>
                  </label>
                )}
              </>
            )}
            {(action === "source.update" || action === "source.delete") && (
              <label>
                Incoming connection
                <select
                  required
                  value={form.source_id}
                  onChange={(e) => {
                    const selected = snapshot?.sources.find(
                      (v) => v.id === e.target.value,
                    );
                    setForm((current) => ({
                      ...current,
                      source_id: e.target.value,
                      name: selected?.name || "",
                      is_active: String(selected?.is_active ?? true),
                      reference_path: selected?.reference_path || "",
                    }));
                    setApproval(null);
                    setPreview(null);
                    setApprovedPayload(null);
                  }}
                >
                  <option value="">Select a connection</option>
                  {snapshot?.sources.map((src) => (
                    <option key={src.id} value={src.id}>
                      {src.name} ({src.provider})
                    </option>
                  ))}
                </select>
              </label>
            )}
            {action === "source.update" && source && (
              <>
                <label>
                  Connection name
                  <input
                    required
                    maxLength={120}
                    value={form.name}
                    onChange={(e) => field("name", e.target.value)}
                  />
                </label>
                <label>
                  Status
                  <select
                    value={form.is_active}
                    onChange={(e) => field("is_active", e.target.value)}
                  >
                    <option value="true">Active</option>
                    <option value="false">Disabled</option>
                  </select>
                </label>
                {source.routing === "reference" && (
                  <label>
                    Reference field path
                    <input
                      maxLength={160}
                      value={form.reference_path}
                      onChange={(e) => field("reference_path", e.target.value)}
                    />
                  </label>
                )}
                <p>
                  Provider and signing verification settings stay in the secure
                  dashboard.
                </p>
              </>
            )}
            {action === "source.delete" && (
              <p>
                Deletion is allowed only for unused connections without routing
                or history. Disable a connection instead if it has existing
                activity.
              </p>
            )}
            {action === "route.create" && (
              <>
                <label>
                  Incoming connection
                  <select
                    required
                    value={form.source}
                    onChange={(e) => field("source", e.target.value)}
                  >
                    <option value="">Choose connection</option>
                    {snapshot?.sources
                      .filter((s) => s.routing === "rules")
                      .map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.name}
                        </option>
                      ))}
                  </select>
                </label>
                <label>
                  Destination
                  <select
                    required
                    value={form.endpoint}
                    onChange={(e) => field("endpoint", e.target.value)}
                  >
                    <option value="">Choose destination</option>
                    {snapshot?.destinations
                      .filter((d) => d.is_active)
                      .map((d) => (
                        <option key={d.id} value={d.id}>
                          {d.name}
                        </option>
                      ))}
                  </select>
                </label>
                <label>
                  Event pattern
                  <input
                    required
                    maxLength={160}
                    value={form.event_pattern}
                    onChange={(e) => field("event_pattern", e.target.value)}
                  />
                </label>
                <label>
                  Match field path (optional)
                  <input
                    maxLength={160}
                    value={form.match_path}
                    onChange={(e) => field("match_path", e.target.value)}
                  />
                </label>
                <label>
                  Match field value (optional)
                  <input
                    maxLength={255}
                    value={form.match_value}
                    onChange={(e) => field("match_value", e.target.value)}
                  />
                </label>
              </>
            )}
            {(action === "route.delete" || action === "route.update") && (
              <label>
                Event route
                <select
                  required
                  value={form.route_id}
                  onChange={(e) => {
                    const selected = snapshot?.routes.find(
                      (route) => route.id === e.target.value,
                    );
                    setForm((current) => ({
                      ...current,
                      route_id: e.target.value,
                      endpoint: selected?.endpoint || "",
                      event_pattern: selected?.event_pattern || "*",
                      match_path: selected?.match_path || "",
                      match_value: selected?.match_value || "",
                      is_active: String(selected?.is_active ?? true),
                    }));
                    setApproval(null);
                    setPreview(null);
                    setApprovedPayload(null);
                  }}
                >
                  <option value="">Choose route</option>
                  {snapshot?.routes.map((route) => (
                    <option key={route.id} value={route.id}>
                      {route.event_pattern} ({route.id.slice(0, 8)}…)
                    </option>
                  ))}
                </select>
              </label>
            )}
            {action === "route.update" && form.route_id && (
              <>
                <label>
                  Forward to destination
                  <select
                    required
                    value={form.endpoint}
                    onChange={(e) => field("endpoint", e.target.value)}
                  >
                    <option value="">Choose destination</option>
                    {snapshot?.destinations.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Event pattern
                  <input
                    required
                    maxLength={160}
                    value={form.event_pattern}
                    onChange={(e) => field("event_pattern", e.target.value)}
                  />
                </label>
                <label>
                  Match field path (optional)
                  <input
                    maxLength={160}
                    value={form.match_path}
                    onChange={(e) => field("match_path", e.target.value)}
                  />
                </label>
                <label>
                  Match field value (optional)
                  <input
                    maxLength={255}
                    value={form.match_value}
                    onChange={(e) => field("match_value", e.target.value)}
                  />
                </label>
                <label>
                  Route status
                  <select
                    value={form.is_active}
                    onChange={(e) => field("is_active", e.target.value)}
                  >
                    <option value="true">Active</option>
                    <option value="false">Disabled</option>
                  </select>
                </label>
              </>
            )}
            {(action === "destination.update" ||
              action === "destination.delete") && (
              <label>
                Receiving destination
                <select
                  required
                  value={form.destination_id}
                  onChange={(e) => {
                    const selected = snapshot?.destinations.find(
                      (d) => d.id === e.target.value,
                    );
                    setForm((current) => ({
                      ...current,
                      destination_id: e.target.value,
                      name: selected?.name || "",
                      url: suggestNetHost(
                        selected?.url || "",
                        suggestNetFromCom,
                      ),
                      is_active: String(selected?.is_active ?? true),
                    }));
                    setApproval(null);
                    setPreview(null);
                    setApprovedPayload(null);
                  }}
                >
                  <option value="">Choose destination</option>
                  {snapshot?.destinations.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {action === "destination.update" && form.destination_id && (
              <>
                <label>
                  Destination name
                  <input
                    required
                    maxLength={120}
                    value={form.name}
                    onChange={(e) => field("name", e.target.value)}
                  />
                </label>
                <label>
                  HTTPS receiver URL
                  <input
                    required
                    type="url"
                    maxLength={500}
                    value={form.url}
                    onChange={(e) => field("url", e.target.value)}
                  />
                </label>
                <p>
                  The current URL is shown when you select a destination. Verify
                  any suggested hostname and preserve the receiving path.
                </p>
                <label>
                  Destination status
                  <select
                    value={form.is_active}
                    onChange={(e) => field("is_active", e.target.value)}
                  >
                    <option value="true">Active</option>
                    <option value="false">Disabled</option>
                  </select>
                </label>
              </>
            )}
            {action === "destination.delete" && (
              <p>
                Only unused destinations without delivery history or active
                routing dependencies can be deleted. Disable an existing
                receiver instead.
              </p>
            )}
            {action === "destination.create" && (
              <>
                <label>
                  Destination name
                  <input
                    required
                    maxLength={120}
                    value={form.name}
                    onChange={(e) => field("name", e.target.value)}
                  />
                </label>
                <label>
                  HTTPS receiver URL
                  <input
                    required
                    type="url"
                    maxLength={500}
                    value={form.url}
                    onChange={(e) => field("url", e.target.value)}
                  />
                </label>
              </>
            )}
            <button
              type="submit"
              className="hs-support-primary"
              disabled={busy}
            >
              {busy ? "Checking…" : "Review action"}
            </button>
          </form>
          {preview && approval && (
            <div
              className="hs-support-action-review"
              role="region"
              aria-label="Review project change"
            >
              <strong>
                Confirm {ACTIONS.find((item) => item.value === action)?.title}
              </strong>
              <dl>
                {Object.entries(preview).map(([key, value]) => (
                  <div key={key}>
                    <dt>{key.replaceAll("_", " ")}</dt>
                    <dd>{String(value)}</dd>
                  </div>
                ))}
              </dl>
              <p>
                Approval expires after five minutes. Check the project and
                values carefully.
              </p>
              <div className="hs-support-action-buttons">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    setApproval(null);
                    setPreview(null);
                    setApprovedPayload(null);
                  }}
                >
                  Cancel
                </button>
                <button
                  type="button"
                  className="hs-support-primary"
                  disabled={busy}
                  onClick={() => void confirm()}
                >
                  {busy ? "Applying…" : "Confirm and apply"}
                </button>
              </div>
            </div>
          )}
          {result && <p role="status">{result}</p>}
          {oneTimeSecret && (
            <OneTimeSecretModal
              secret={oneTimeSecret}
              title="Save your signing secret"
              description="This secret is shown only once. Never paste it into support chat."
              copyLabel="Copy secret"
              onDone={() => {
                setOneTimeSecret("");
                onCredentialGuardChange?.(false);
              }}
            />
          )}
        </section>
      )}
    </div>
  );
}
