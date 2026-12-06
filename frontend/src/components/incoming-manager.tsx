"use client";

import toast from "react-hot-toast";

import { FormEvent, useRef, useState } from "react";
import Link from "next/link";
import { Code2, CreditCard, Github, ShoppingBag, Wallet } from "lucide-react";

import { advancedRouteAvailable, canEditRouteConditions, editRouteSubmission, parseRouteConditions, routeConditionsMatch, routeSubmission } from "@/lib/incoming-route-capabilities";
import { IncomingTestGuide } from "@/components/incoming-test-guide";
import { OneTimeSecretModal } from "@/components/one-time-secret-modal";

import type {
  IncomingBinding,
  IncomingRegistrationKey,
  IncomingRoute,
  IncomingSource,
} from "@/lib/console-entities";
import type { Destination } from "@/lib/types";

const providers = [
  {
    value: "custom",
    label: "Custom",
    description: "Verify requests from your own application.",
    Icon: Code2,
  },
  {
    value: "paystack",
    label: "Paystack",
    description: "Receive payment and transfer events.",
    Icon: Wallet,
  },
  {
    value: "github",
    label: "GitHub",
    description: "Receive build and repository events.",
    Icon: Github,
  },
  {
    value: "stripe",
    label: "Stripe",
    description: "Receive payment and subscription events.",
    Icon: CreditCard,
  },
  {
    value: "shopify",
    label: "Shopify",
    description: "Receive store events through Go.",
    Icon: ShoppingBag,
  },
] as const;
type Provider = (typeof providers)[number]["value"];
type Reply = {
  detail?: unknown;
  id?: string;
  signing_secret?: string;
  key?: string;
  created?: boolean;
  default_route?: IncomingRoute;
  ingest_origin?: string;
  runtime?: IncomingSource["runtime"];
  advanced_conditions?: boolean;
  edit_advanced_conditions?: boolean;
  conditions?: unknown;
};
function responseError(body: Reply): string {
  if (typeof body.detail === "string") return body.detail;
  if (body.detail && typeof body.detail === "object")
    return "Please check the supplied fields.";
  return "Please check your connection settings and try again.";
}

export function IncomingManager({
  projectId,
  canManage,
  destinations,
  initialSources,
  shopifyIngestOrigin,
  goCustomEnabled,
  initialRoutes,
  initialBindings,
  initialKeys,
}: {
  projectId: string;
  canManage: boolean;
  destinations: Destination[];
  initialSources: IncomingSource[];
  shopifyIngestOrigin?: string;
  goCustomEnabled?: boolean;
  initialRoutes: IncomingRoute[];
  initialBindings: IncomingBinding[];
  initialKeys: IncomingRegistrationKey[];
}) {
  const [sources, setSources] = useState(initialSources);
  const [routes, setRoutes] = useState(initialRoutes);
  const [bindings, setBindings] = useState(initialBindings);
  const [keys, setKeys] = useState(initialKeys);
  const [sourceName, setSourceName] = useState("");
  const [referencePath, setReferencePath] = useState("");
  const [provider, setProvider] = useState<Provider>("custom");
  const [routing, setRouting] = useState<string>("rules");
  const [secret, setSecret] = useState("");
  const [sourceId, setSourceId] = useState("");
  const activeDestinations = destinations.filter((d) => d.is_active);
  const preferredDestination =
    activeDestinations.length === 1 ? activeDestinations[0].id : "";
  const [destinationId, setDestinationId] = useState(preferredDestination);
  const [defaultDestinationId, setDefaultDestinationId] =
    useState(preferredDestination);
  const [pattern, setPattern] = useState("*");
  const [matchPath, setMatchPath] = useState("");
  const [matchValue, setMatchValue] = useState("");
  const [advancedSource, setAdvancedSource] = useState("");
  const [conditionText, setConditionText] = useState('{"mode":"all","rules":[{"path":"data.status","op":"eq","value":"confirmed"}]}');
  const [routeUnconfirmed, setRouteUnconfirmed] = useState(false);
  const [editingConditions, setEditingConditions] = useState<{ routeId: string; text: string } | null>(null);
  const [unknownConditionSave, setUnknownConditionSave] = useState<string | null>(null);
  const conditionSavePending = useRef(false);
  const advanced = sources.some(source => source.id === sourceId && advancedSource === source.id && advancedRouteAvailable(source));
  const conditions = advanced ? parseRouteConditions(conditionText) : null;
  const [reference, setReference] = useState("");
  const [keyName, setKeyName] = useState("");
  const [expiresDays, setExpiresDays] = useState("90");
  const [newCredential, setNewCredential] = useState("");
  const [credentialKind, setCredentialKind] = useState<
    "source" | "registration"
  >("source");
  const [newSource, setNewSource] = useState<IncomingSource | null>(null);

  const [busy, setBusy] = useState(false);
  const [editingSource, setEditingSource] = useState<string | null>(null);
  const [newProviderSecret, setNewProviderSecret] = useState("");
  const root = "/api/control/projects/" + projectId + "/incoming/";
  const ingestOrigin =
    process.env.NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN?.replace(/\/$/, "");
  const goRuleOnly =
    provider === "shopify" || (goCustomEnabled && provider === "custom");

  async function copySourceId(id: string) {
    try {
      await navigator.clipboard.writeText(id);
      toast.success("Source ID copied.");
    } catch {
      toast.error("Could not copy. Select the Source ID text manually.");
    }
  }

  function webhookURL(source: IncomingSource) {
    const origin =
      source.ingest_origin ||
      (source.runtime === "go" || source.provider === "shopify"
        ? ""
        : ingestOrigin);
    return origin
      ? origin.replace(/\/$/, "") + "/ingest/v1/" + source.id + "/"
      : "";
  }

  async function copyWebhookURL(source: IncomingSource) {
    try {
      await navigator.clipboard.writeText(webhookURL(source));
      toast.success("Webhook URL copied.");
    } catch {
      toast.error("Could not copy. Select the webhook URL manually.");
    }
  }

  async function act(
    route: string,
    payload: Record<string, unknown>,
    method: "POST" | "PATCH" = "POST",
  ): Promise<Reply> {
    const response = await fetch(root + route, {
      method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const body = (await response.json()) as Reply;
    if (!response.ok) throw new Error(responseError(body));
    return body;
  }

  async function createSource(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);

    setNewCredential("");
    try {
      const payload = {
        name: sourceName,
        provider,
        routing,
        signing_secret: secret,
        reference_path: referencePath,
        ...(routing === "rules" && defaultDestinationId
          ? { default_destination: defaultDestinationId }
          : {}),
      };
      const response = await act("sources", payload);
      if (!response.id) throw new Error("No source was returned.");
      const connection: IncomingSource = {
        id: response.id,
        name: sourceName,
        provider,
        routing,
        reference_path: referencePath,
        is_active: provider !== "stripe" || Boolean(secret),
        created_at: new Date().toISOString(),
        ingest_origin: response.ingest_origin,
        runtime: response.runtime,
        advanced_conditions: response.advanced_conditions === true,
        edit_advanced_conditions: response.edit_advanced_conditions === true,
      };
      setSources((old) => [connection, ...old]);
      setNewSource(connection);
      setCredentialKind("source");
      setNewCredential(response.signing_secret ?? "");
      if (response.default_route)
        setRoutes((old) => [response.default_route!, ...old]);
      setSourceId(response.id);
      setSourceName("");
      setSecret("");
      setReferencePath("");
      toast.success(
        provider === "stripe" && !secret
          ? "Source created inactive. Set the provider secret after registering its ingest URL."
          : "Incoming source created.",
      );
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function updateSecret(source: IncomingSource) {
    const value = newProviderSecret.trim();
    if (!value || busy) return;
    setBusy(true);

    setNewCredential("");
    try {
      await act("sources/" + source.id + "/secret", { signing_secret: value });
      setSources((old) =>
        old.map((item) =>
          item.id === source.id ? { ...item, is_active: true } : item,
        ),
      );
      toast.success("Provider verification secret saved and source activated.");
      setNewProviderSecret("");
      setEditingSource(null);
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function createRoute(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !canManage || routeUnconfirmed || (advanced && !conditions)) return;
    setBusy(true);

    try {
      const submission = routeSubmission(
        { source: sourceId, endpoint: destinationId, event_pattern: pattern },
        advanced ? conditionText : null,
        matchPath,
        matchValue,
      );
      if (!submission) return;
      // A missing typed endpoint is an error, never a reason to create a broader legacy route.
      const result = await act(submission.path, submission.payload);
      if (advanced && (!result.id || !conditions || !routeConditionsMatch(conditions, result.conditions))) {
        setRouteUnconfirmed(true);
        throw new Error("Could not confirm the new route. Refresh before trying again.");
      }
      if (!result.id) throw new Error("No route was returned.");
      setRoutes((old) => [
        ...old,
        {
          id: result.id!,
          source: sourceId,
          endpoint: destinationId,
          event_pattern: pattern,
          match_path: advanced ? "" : matchPath,
          match_value: advanced ? "" : matchValue,
          ...(advanced ? { conditions: result.conditions } : {}),
          is_active: true,
        },
      ]);
      setMatchPath("");
      setMatchValue("");
      toast.success("Event route created.");
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function updateRouteConditions(event: FormEvent<HTMLFormElement>, route: IncomingRoute) {
    event.preventDefault();
    if (busy || conditionSavePending.current || unknownConditionSave === route.id ||
        editingConditions?.routeId !== route.id) return;
    const source = sources.find(item => item.id === route.source);
    const submission = editRouteSubmission(canManage, source, route, editingConditions.text);
    if (!submission) return;
    conditionSavePending.current = true;
    setBusy(true);
    try {
      const result = await act(submission.path, { conditions: submission.conditions }, "PATCH");
      if (result.id !== route.id || !routeConditionsMatch(submission.conditions, result.conditions)) {
        setUnknownConditionSave(route.id);
        throw new Error("Could not confirm the update. Refresh before editing again.");
      }
      setRoutes(items => items.map(item => item.id === route.id ? { ...item, conditions: result.conditions } : item));
      setEditingConditions(null);
      toast.success("Route conditions saved.");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Could not save route conditions.");
    } finally {
      conditionSavePending.current = false;
      setBusy(false);
    }
  }

  async function createBinding(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);

    try {
      const result = await act("bindings", {
        source: sourceId,
        endpoint: destinationId,
        reference,
      });
      if (!result.id) throw new Error("No binding was returned.");
      setBindings((old) => [
        ...old,
        {
          id: result.id!,
          source: sourceId,
          endpoint: destinationId,
          reference,
        },
      ]);
      setReference("");
      toast.success("Reference registered for this source.");
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function issueKey(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);

    setNewCredential("");
    try {
      const result = await act("registration-keys", {
        source: sourceId,
        endpoint: destinationId,
        name: keyName,
        expires_days: Number(expiresDays),
      });
      if (!result.id || !result.key)
        throw new Error("No credential was returned.");
      setCredentialKind("registration");
      setNewCredential(result.key);
      setKeys((old) => [
        ...old,
        {
          id: result.id!,
          source: sourceId,
          endpoint: destinationId,
          name: keyName,
          masked_key: "Issued (shown above once)",
          is_active: true,
          expires_at: new Date(
            Date.now() + Number(expiresDays) * 86400000,
          ).toISOString(),
        },
      ]);
      setKeyName("");
      toast.success("Registration credential issued.");
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function revoke(key: IncomingRegistrationKey) {
    if (!window.confirm("Revoke this registration key immediately?")) return;
    setBusy(true);

    try {
      await act("registration-keys/" + key.id + "/revoke", {});
      setKeys((old) =>
        old.map((item) =>
          item.id === key.id ? { ...item, is_active: false } : item,
        ),
      );
      toast.success("Registration key revoked.");
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const selected = sources.find((item) => item.id === sourceId);
  const selectedDestination = activeDestinations.find(
    (item) => item.id === destinationId,
  );
  const configured = routes.length + bindings.length > 0;
  const providerInstructions: Record<string, string> = {
    custom:
      "Hookstride generates a strong signing secret and shows it only once. Use it in your server, IoT gateway or automation; do not invent a weak secret.",
    paystack:
      "Prefer the Paystack endpoint's whsec_ webhook signing secret for timestamped webhooks. Older X-Paystack-Signature endpoints may require the full-access sk_ API key; assess that risk before using legacy verification. These are not Hookstride API keys.",
    github:
      "Use the webhook secret configured in your GitHub repository. Set content type to application/json. Events normalize to github.event.",
    stripe:
      "Use the webhook endpoint signing secret beginning whsec_. You can create the source first, register its URL with Stripe, then return to set the secret.",
    shopify:
      "Use your Shopify app signing secret. After saving, allow one minute for Go to sync the connection before sending a webhook.",
  };
  return (
    <div className="workspace-panels">
      <nav aria-label="Set up a connection" className="incoming-setup-flow">
        <a href="#incoming-source">
          <span className="incoming-flow-index">01</span>
          <span>
            <strong>Connect a sender</strong>
            <small>
              {sources.length
                ? sources.length + " configured"
                : "Create a signed source"}
            </small>
          </span>
        </a>
        <a href="#incoming-destination">
          <span className="incoming-flow-index">02</span>
          <span>
            <strong>Choose a destination</strong>
            <small>
              {activeDestinations.length
                ? activeDestinations.length + " available"
                : "Add a receiver"}
            </small>
          </span>
        </a>
        <a href="#incoming-routing">
          <span className="incoming-flow-index">03</span>
          <span>
            <strong>Configure routing</strong>
            <small>
              {configured
                ? "Routing configured"
                : "Choose which events go where"}
            </small>
          </span>
        </a>
        <a href="#incoming-test">
          <span className="incoming-flow-index">04</span>
          <span>
            <strong>Test the webhook</strong>
            <small>Verify delivery and activity</small>
          </span>
        </a>
      </nav>

      {newCredential && (
        <OneTimeSecretModal
          secret={newCredential}
          title={
            credentialKind === "source"
              ? "Save your connection signing secret"
              : "Save your registration key"
          }
          description={
            credentialKind === "source"
              ? "This secret is shown only once. Store it with your sender's credentials."
              : "This registration key is shown only once. Store it securely."
          }
          copyLabel={credentialKind === "source" ? "Copy secret" : "Copy key"}
          extraAction={
            credentialKind === "source" && newSource && webhookURL(newSource)
              ? {
                  label: "Copy webhook URL",
                  onClick: () => void copyWebhookURL(newSource),
                }
              : undefined
          }
          onDone={() => setNewCredential("")}
        />
      )}
      <section className="workspace-card" id="incoming-source">
        <p className="incoming-section-label">STEP 01 · RECEIVE EVENTS</p>
        <h2>Connect a sender</h2>
        {canManage && (
          <form
            onSubmit={createSource}
            className="mt-6 grid gap-3 md:grid-cols-2"
          >
            <fieldset
              className="destination-modes md:col-span-2"
              disabled={busy}
            >
              <legend>Provider</legend>
              {providers.map(({ value, label, description, Icon }) => (
                <label key={value}>
                  <input
                    type="radio"
                    name="incoming-provider"
                    value={value}
                    disabled={value === "shopify" && !shopifyIngestOrigin}
                    checked={provider === value}
                    onChange={() => {
                      setProvider(value);
                      setSecret("");
                      if (
                        value === "shopify" ||
                        (value === "custom" && goCustomEnabled)
                      ) {
                        setRouting("rules");
                        setReferencePath("");
                      }
                    }}
                  />
                  <Icon size={18} aria-hidden />
                  <span>
                    <strong>{label}</strong>
                    <small>
                      {value === "shopify" && !shopifyIngestOrigin
                        ? "Requires a public HTTPS ingress URL for Go staging."
                        : description}
                    </small>
                  </span>
                </label>
              ))}
            </fieldset>
            <label>
              <span className="mb-2 block text-sm">Source name</span>
              <input
                className="field"
                maxLength={120}
                required
                value={sourceName}
                onChange={(e) => setSourceName(e.target.value)}
                placeholder="Device telemetry or GitHub updates"
              />
            </label>
            {!goRuleOnly && (
              <label>
                <span className="mb-2 block text-sm">Routing mode</span>
                <select
                  className="field"
                  value={routing}
                  onChange={(e) => setRouting(e.target.value)}
                >
                  <option value="rules">Event rules</option>
                  <option value="reference">Reference binding</option>
                </select>
              </label>
            )}
            {routing === "rules" && (
              <label>
                <span className="mb-2 block text-sm">
                  Default destination
                  {provider === "shopify" ? "" : " (optional)"}
                </span>
                <select
                  className="field"
                  required={provider === "shopify"}
                  value={defaultDestinationId}
                  onChange={(e) => setDefaultDestinationId(e.target.value)}
                >
                  <option value="">
                    {provider === "shopify"
                      ? "Choose an active destination"
                      : "No default — only events matching your rules"}
                  </option>
                  {activeDestinations.map((destination) => (
                    <option value={destination.id} key={destination.id}>
                      {destination.name}
                    </option>
                  ))}
                </select>
                {provider !== "shopify" && (
                  <span className="workspace-muted text-sm">
                    Leave empty to forward only matching events. Add your event
                    rules below after creating the source.
                  </span>
                )}
                {!activeDestinations.length && (
                  <Link
                    href={"/dashboard/projects/" + projectId + "/destinations"}
                    className="guide-link text-sm"
                  >
                    Add a destination first →
                  </Link>
                )}
              </label>
            )}
            {provider !== "custom" && (
              <label>
                <span className="mb-2 block text-sm">
                  Provider verification secret{" "}
                  {provider === "stripe" ? "(optional until registered)" : ""}
                </span>
                <input
                  className="field"
                  type="password"
                  autoComplete="new-password"
                  maxLength={255}
                  required={provider !== "stripe"}
                  value={secret}
                  onChange={(e) => setSecret(e.target.value)}
                  placeholder={
                    provider === "stripe"
                      ? "whsec_..."
                      : provider === "github"
                        ? "GitHub repository webhook secret"
                        : provider === "shopify"
                          ? "Shopify app signing secret"
                          : "Provider test secret"
                  }
                />
              </label>
            )}
            <p className="incoming-provider-hint md:col-span-2">
              {providerInstructions[provider]}
            </p>
            {!goRuleOnly && (
              <label className="md:col-span-2">
                <span className="mb-2 block text-sm">
                  Reference JSON field (optional)
                </span>
                <input
                  className="field"
                  maxLength={160}
                  value={referencePath}
                  onChange={(e) => setReferencePath(e.target.value)}
                  placeholder="context.task_id"
                />
              </label>
            )}
            <button className="btn md:col-span-2" disabled={busy}>
              Create incoming source
            </button>
          </form>
        )}
        <div className="workspace-scroll">
          <table className="workspace-table">
            <thead>
              <tr>
                <th scope="col">Source</th>
                <th scope="col">Provider</th>
                <th scope="col">Ingest URL path</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              {sources.map((src) => (
                <tr key={src.id}>
                  <td>
                    <strong>{src.name}</strong>
                    <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1">
                      <span className="muted text-xs">Source ID</span>
                      <code className="select-all break-all font-mono text-xs">
                        {src.id}
                      </code>
                      <button
                        type="button"
                        className="text-xs underline underline-offset-2"
                        aria-label={`Copy Source ID for ${src.name}`}
                        onClick={() => void copySourceId(src.id)}
                      >
                        Copy ID
                      </button>
                    </div>
                    <span className="muted text-xs">{src.routing}</span>
                  </td>
                  <td>{src.provider}</td>
                  <td>
                    {webhookURL(src) ? (
                      <div className="flex flex-wrap items-center gap-2">
                        <code className="select-all break-all font-mono text-xs">
                          {webhookURL(src)}
                        </code>
                        <button
                          type="button"
                          className="text-xs underline underline-offset-2"
                          aria-label={`Copy webhook URL for ${src.name}`}
                          onClick={() => void copyWebhookURL(src)}
                        >
                          Copy URL
                        </button>
                      </div>
                    ) : (
                      <span className="workspace-muted">
                        Ingress URL unavailable
                      </span>
                    )}
                  </td>
                  <td>
                    {src.is_active ? "Active" : "Inactive"}{" "}
                    {canManage &&
                      src.provider !== "custom" &&
                      (editingSource === src.id ? (
                        <span className="incoming-secret-editor">
                          <label
                            className="sr-only"
                            htmlFor={"secret-" + src.id}
                          >
                            Provider secret
                          </label>
                          <input
                            id={"secret-" + src.id}
                            type="password"
                            autoComplete="off"
                            maxLength={255}
                            placeholder="Provider signing secret"
                            value={newProviderSecret}
                            onChange={(e) =>
                              setNewProviderSecret(e.target.value)
                            }
                          />
                          <button
                            type="button"
                            className="workspace-button workspace-button-alt"
                            disabled={busy || !newProviderSecret.trim()}
                            onClick={() => void updateSecret(src)}
                          >
                            Save
                          </button>
                          <button
                            type="button"
                            className="workspace-button workspace-button-alt"
                            onClick={() => {
                              setEditingSource(null);
                              setNewProviderSecret("");
                            }}
                          >
                            Cancel
                          </button>
                        </span>
                      ) : (
                        <button
                          type="button"
                          disabled={busy}
                          className="workspace-button workspace-button-alt"
                          onClick={() => {
                            setEditingSource(src.id);
                            setNewProviderSecret("");
                          }}
                        >
                          Set secret
                        </button>
                      ))}
                  </td>
                </tr>
              ))}
              {sources.length === 0 && (
                <tr>
                  <td className="muted" colSpan={4}>
                    No incoming sources yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
      <section className="workspace-card" id="incoming-destination">
        <p className="incoming-section-label">STEP 02 · SELECT RECEIVER</p>
        <h2>Choose where events go</h2>
        {activeDestinations.length === 0 && (
          <div className="incoming-caution">
            No active destinations yet.{" "}
            <Link href={"/dashboard/projects/" + projectId + "/destinations"}>
              Add a destination →
            </Link>
          </div>
        )}
        {canManage && (
          <div id="incoming-routing" className="incoming-routing-controls">
            <p className="incoming-section-label">
              STEP 03 · ROUTE VERIFIED EVENTS
            </p>
            <h3>Configure routing</h3>
            <div className="mt-5 grid gap-4 md:grid-cols-2">
              <label>
                <span className="mb-2 block text-sm">Source</span>
                <select
                  className="field"
                  value={sourceId}
                  onChange={(e) => setSourceId(e.target.value)}
                >
                  <option value="">Select a source</option>
                  {sources.map((src) => (
                    <option value={src.id} key={src.id}>
                      {src.name} ({src.routing})
                    </option>
                  ))}
                </select>
              </label>
              <label>
                <span className="mb-2 block text-sm">Destination</span>
                <select
                  className="field"
                  value={destinationId}
                  onChange={(e) => setDestinationId(e.target.value)}
                >
                  <option value="">Select a destination</option>
                  {destinations
                    .filter((d) => d.is_active)
                    .map((d) => (
                      <option value={d.id} key={d.id}>
                        {d.name}
                      </option>
                    ))}
                </select>
              </label>
            </div>
            {selected?.routing === "rules" && (
              <form
                onSubmit={createRoute}
                className="mt-5 flex flex-wrap items-end gap-3"
              >
                <label className="min-w-56 flex-1">
                  <span className="mb-2 block text-sm">Event pattern</span>
                  <input
                    className="field"
                    required
                    maxLength={160}
                    value={pattern}
                    onChange={(e) => setPattern(e.target.value)}
                    placeholder="task.* or sensor.*"
                  />
                </label>
                {!advanced && <>
                <label className="min-w-40 flex-1">
                  <span className="mb-2 block text-sm">
                    Match JSON path (optional)
                  </span>
                  <input
                    className="field"
                    value={matchPath}
                    maxLength={160}
                    onChange={(e) => setMatchPath(e.target.value)}
                    placeholder="data.status"
                  />
                </label>
                <label className="min-w-36 flex-1">
                  <span className="mb-2 block text-sm">Match value</span>
                  <input
                    className="field"
                    value={matchValue}
                    maxLength={255}
                    onChange={(e) => setMatchValue(e.target.value)}
                    placeholder="confirmed"
                  />
                </label>
                </>}
                {advancedRouteAvailable(selected) && (
                  <label className="w-full">
                    <input
                      type="checkbox"
                      checked={advanced}
                      disabled={busy || routeUnconfirmed}
                      onChange={(event) => setAdvancedSource(event.target.checked ? sourceId : "")}
                    />{" "}
                    Use advanced conditions
                  </label>
                )}
                {advanced && (
                  <label className="workspace-field w-full">
                    <span>Conditions (JSON)</span>
                    <textarea
                      className="workspace-contract-json"
                      rows={5}
                      maxLength={4096}
                      spellCheck={false}
                      value={conditionText}
                      onChange={(event) => setConditionText(event.target.value)}
                    />
                    <span className="workspace-muted">Match all or any of up to five JSON field checks.</span>
                    {!conditions && <span role="status">Enter valid conditions before adding the route.</span>}
                  </label>
                )}
                {routeUnconfirmed && <p role="alert">Refresh to check whether the route was saved before trying again.</p>}
                <button
                  disabled={
                    busy ||
                    !destinationId ||
                    routeUnconfirmed ||
                    (advanced ? !conditions : Boolean(matchPath) !== Boolean(matchValue))
                  }
                  className="workspace-button"
                >
                  Add event route
                </button>
              </form>
            )}
            {selected?.routing === "reference" && (
              <div className="mt-5 space-y-5">
                <form
                  onSubmit={createBinding}
                  className="flex flex-wrap items-end gap-3"
                >
                  <label className="min-w-56 flex-1">
                    <span className="mb-2 block text-sm">
                      Trusted reference
                    </span>
                    <input
                      className="field"
                      required
                      maxLength={255}
                      value={reference}
                      onChange={(e) => setReference(e.target.value)}
                      placeholder="task-104"
                    />
                  </label>
                  <button
                    className="workspace-button"
                    disabled={busy || !destinationId}
                  >
                    Bind reference
                  </button>
                </form>
                <form
                  onSubmit={issueKey}
                  className="flex flex-wrap items-end gap-3"
                >
                  <label className="min-w-56 flex-1">
                    <span className="mb-2 block text-sm">
                      Registration key name
                    </span>
                    <input
                      className="field"
                      required
                      maxLength={120}
                      value={keyName}
                      onChange={(e) => setKeyName(e.target.value)}
                      placeholder="Collaboration backend"
                    />
                  </label>
                  <label>
                    <span className="mb-2 block text-sm">Expiry (days)</span>
                    <input
                      type="number"
                      min={1}
                      max={365}
                      className="field w-28"
                      required
                      value={expiresDays}
                      onChange={(e) => setExpiresDays(e.target.value)}
                    />
                  </label>
                  <button
                    className="workspace-button workspace-button-alt"
                    disabled={busy || !destinationId}
                  >
                    Issue reference registration key
                  </button>
                </form>
              </div>
            )}
          </div>
        )}
      </section>
      <IncomingTestGuide
        projectId={projectId}
        source={selected}
        destination={selectedDestination}
        routes={routes}
        bindings={bindings}
        ingestOrigin={
          selected?.ingest_origin ||
          (selected?.runtime === "go" || selected?.provider === "shopify"
            ? undefined
            : ingestOrigin)
        }
      />
      <section className="workspace-card">
        <h2>Event routing rules</h2>
        <div className="workspace-scroll">
          <table className="workspace-table">
            <thead>
              <tr>
                <th scope="col">Source</th>
                <th scope="col">Destination</th>
                <th scope="col">Pattern</th>
              </tr>
            </thead>
            <tbody>
              {routes.map((r) => (
                <tr key={r.id}>
                  <td>
                    {sources.find((s) => s.id === r.source)?.name || r.source}
                  </td>
                  <td>
                    {destinations.find((d) => d.id === r.endpoint)?.name ||
                      r.endpoint}
                  </td>
                  <td>
                    {r.event_pattern}
                    {r.conditions && typeof r.conditions === "object" && Object.keys(r.conditions).length > 0 ? (
                      <details>
                        <summary>Advanced conditions</summary>
                        <pre className="whitespace-pre-wrap break-all">{JSON.stringify(r.conditions, null, 2)}</pre>
                      </details>
                    ) : null}
                    {canEditRouteConditions(canManage, sources.find(source => source.id === r.source), r) && (
                      editingConditions?.routeId === r.id ? (
                        <form onSubmit={event => void updateRouteConditions(event, r)} className="mt-3 space-y-2">
                          <label className="workspace-field">
                            <span>Conditions (JSON)</span>
                            <textarea
                              className="workspace-contract-json"
                              rows={5}
                              maxLength={4096}
                              spellCheck={false}
                              disabled={busy || unknownConditionSave === r.id}
                              value={editingConditions.text}
                              onChange={event => setEditingConditions({ routeId: r.id, text: event.target.value })}
                            />
                          </label>
                          {unknownConditionSave === r.id && <p role="alert">Refresh to check what was saved.</p>}
                          <div className="workspace-actions">
                            <button className="workspace-button" type="submit"
                              disabled={busy || unknownConditionSave === r.id || !parseRouteConditions(editingConditions.text)}>
                              Save conditions
                            </button>
                            <button className="workspace-button workspace-button-alt" type="button" disabled={busy}
                              onClick={() => setEditingConditions(null)}>Cancel</button>
                          </div>
                        </form>
                      ) : (
                        <button className="workspace-button workspace-button-alt" type="button"
                          disabled={busy || unknownConditionSave === r.id}
                          onClick={() => setEditingConditions({ routeId: r.id, text: JSON.stringify(r.conditions, null, 2) })}>
                          Edit conditions
                        </button>
                      )
                    )}
                  </td>
                </tr>
              ))}
              {routes.length === 0 && (
                <tr>
                  <td className="muted" colSpan={3}>
                    No rules yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
      <section className="workspace-card">
        <h2>Reference bindings</h2>
        <div className="workspace-scroll">
          <table className="workspace-table">
            <thead>
              <tr>
                <th scope="col">Source</th>
                <th scope="col">Reference</th>
                <th scope="col">Destination</th>
              </tr>
            </thead>
            <tbody>
              {bindings.map((b) => (
                <tr key={b.id}>
                  <td>
                    {sources.find((s) => s.id === b.source)?.name || b.source}
                  </td>
                  <td>{b.reference}</td>
                  <td>
                    {destinations.find((d) => d.id === b.endpoint)?.name ||
                      b.endpoint}
                  </td>
                </tr>
              ))}
              {bindings.length === 0 && (
                <tr>
                  <td className="muted" colSpan={3}>
                    No trusted reference bindings.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
      <section className="workspace-card">
        <h2>Registration credentials</h2>
        <p className="incoming-help">
          Registration keys are scoped to one source and one destination. Keep
          them on trusted backend services, not browsers or IoT firmware.
        </p>
        <div className="workspace-scroll">
          <table className="workspace-table">
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Masked key</th>
                <th scope="col">Expires</th>
                <th scope="col">Action</th>
              </tr>
            </thead>
            <tbody>
              {keys.map((k) => (
                <tr key={k.id}>
                  <td>{k.name}</td>
                  <td>
                    <code className="text-xs">{k.masked_key}</code>
                  </td>
                  <td>{new Date(k.expires_at).toLocaleDateString("en-GB")}</td>
                  <td>
                    {k.is_active && canManage && (
                      <button
                        className="workspace-button workspace-button-danger"
                        disabled={busy}
                        onClick={() => void revoke(k)}
                      >
                        Revoke
                      </button>
                    )}
                  </td>
                </tr>
              ))}
              {keys.length === 0 && (
                <tr>
                  <td className="muted" colSpan={4}>
                    No registration credentials issued.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
