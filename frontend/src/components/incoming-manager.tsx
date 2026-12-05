"use client";

import toast from "react-hot-toast";
import styles from "./incoming-connections.module.css";

import { FormEvent, useRef, useState } from "react";
import { readIngressCapacity, type IngressCapacity } from "@/lib/ingress-capacity";
import Link from "next/link";
import { Code2, CreditCard, Github, ShoppingBag, Wallet } from "lucide-react";

import { IncomingDestinationPicker } from "@/components/incoming-destination-picker";
import { singleDestination } from "@/lib/incoming-destination-picker";
import { advancedRouteAvailable, parseRouteConditions, routeConditionsMatch, routeFields, sourceRouteMode } from "@/lib/incoming-route-capabilities";
import { IncomingTestGuide } from "@/components/incoming-test-guide";
import { OneTimeSecretModal } from "@/components/one-time-secret-modal";

import type {
  IncomingBinding,
  IncomingRegistrationKey,
  IncomingRoute,
  IncomingSource,
} from "@/lib/console-entities";
import type { Destination, PageResult } from "@/lib/types";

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
    description: "Receive signed Shopify store events.",
    Icon: ShoppingBag,
  },
] as const;
type Provider = (typeof providers)[number]["value"];
type Reply = {
  detail?: unknown;
  code?: string;
  id?: string;
  signing_secret?: string;
  key?: string;
  created?: boolean;
  default_route?: IncomingRoute;
  ingest_origin?: string;
  runtime?: IncomingSource["runtime"];
  advanced_conditions?: boolean;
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
  destinationPage,
  initialSources,
  initialSourceCapacity = null,
  initialRouteCapacity = null,
  initialBindingCapacity = null,
  initialRegistrationCapacity = null,
  shopifyIngestOrigin,
  goCustomEnabled,
  initialRoutes,
  initialBindings,
  initialKeys,
}: {
  projectId: string;
  canManage: boolean;
  destinationPage: PageResult<Destination>;
  initialSources: IncomingSource[];
  initialSourceCapacity?: IngressCapacity | null;
  initialRouteCapacity?: IngressCapacity | null;
  initialBindingCapacity?: IngressCapacity | null;
  initialRegistrationCapacity?: IngressCapacity | null;
  shopifyIngestOrigin?: string;
  goCustomEnabled?: boolean;
  initialRoutes: IncomingRoute[];
  initialBindings: IncomingBinding[];
  initialKeys: IncomingRegistrationKey[];
}) {
  const [sources, setSources] = useState(initialSources);
  const [sourceCapacity, setSourceCapacity] = useState(initialSourceCapacity);
  const [routeCapacity, setRouteCapacity] = useState(initialRouteCapacity);
  const [bindingCapacity, setBindingCapacity] = useState(initialBindingCapacity);
  const [registrationCapacity, setRegistrationCapacity] = useState(initialRegistrationCapacity);
  const [bindingCapacityKnown, setBindingCapacityKnown] = useState(initialBindingCapacity !== null);
  const [registrationCapacityKnown, setRegistrationCapacityKnown] = useState(initialRegistrationCapacity !== null);
  const [sourceCapacityKnown, setSourceCapacityKnown] = useState(initialSourceCapacity !== null);
  const [routeCapacityKnown, setRouteCapacityKnown] = useState(initialRouteCapacity !== null);
  const [capacityLoading, setCapacityLoading] = useState(false);
  const capacityGeneration = useRef(0);
  const [routes, setRoutes] = useState(initialRoutes);
  const [bindings, setBindings] = useState(initialBindings);
  const [keys, setKeys] = useState(initialKeys);
  const [sourceName, setSourceName] = useState("");
  const [referencePath, setReferencePath] = useState("");
  const [provider, setProvider] = useState<Provider>("custom");
  const [routing, setRouting] = useState<string>("rules");
  const [secret, setSecret] = useState("");
  const [sourceId, setSourceId] = useState("");
  const destinations = destinationPage.results;
  const preferredDestination = singleDestination(destinationPage);
  const [selectedDestination, setSelectedDestination] = useState<Destination | undefined>(preferredDestination);
  const [defaultDestination, setDefaultDestination] = useState<Destination | undefined>(preferredDestination);
  const destinationId = selectedDestination?.id ?? "";
  const defaultDestinationId = defaultDestination?.id ?? "";
  const [pattern, setPattern] = useState("*");
  const [matchPath, setMatchPath] = useState("");
  const [matchValue, setMatchValue] = useState("");
  const selected = sources.find((item) => item.id === sourceId);
  const routeMode = sourceRouteMode(selected);
  const [advanced, setAdvanced] = useState(false);
  const [conditionText, setConditionText] = useState('{"mode":"all","rules":[{"path":"data.status","op":"eq","value":"confirmed"}]}');
  const [routeUnconfirmed, setRouteUnconfirmed] = useState(false);
  const advancedAvailable = advancedRouteAvailable(selected);
  const [editingRoute, setEditingRoute] = useState<string | null>(null);
  const [editedConditionText, setEditedConditionText] = useState("");
  const parsedEditConditions = parseRouteConditions(editedConditionText);
  const conditions = advanced && advancedAvailable ? parseRouteConditions(conditionText) : null;
  const basicFields = routeFields(selected, pattern, advanced ? "" : matchPath, advanced ? "" : matchValue);
  const ruleFields = advanced ? (conditions && basicFields ? {...basicFields, conditions} : null) : basicFields;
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
  const shopifyUnavailable = provider === "shopify" && !shopifyIngestOrigin;
  const goRuleOnly =
    provider === "shopify" || (goCustomEnabled && provider === "custom");

  async function refreshCapacity() {
    const generation = ++capacityGeneration.current;
    setCapacityLoading(true);
    setSourceCapacity(null);
    setRouteCapacity(null);
    setBindingCapacity(null);
    setRegistrationCapacity(null);
    async function read(resource: "sources" | "routes" | "bindings" | "registration-keys") {
      try {
        const response = await fetch(root + resource, { cache: "no-store", signal: AbortSignal.timeout(5000) });
        return response.ok ? readIngressCapacity(await response.json()) : null;
      } catch {
        return null;
      }
    }
    const [source, route, binding, registration] = await Promise.all([read("sources"), read("routes"), read("bindings"), read("registration-keys")]);
    if (generation !== capacityGeneration.current) return;
    setSourceCapacity(source);
    setRouteCapacity(route);
    setBindingCapacity(binding);
    setRegistrationCapacity(registration);
    if (binding) setBindingCapacityKnown(true);
    if (registration) setRegistrationCapacityKnown(true);
    if (source) setSourceCapacityKnown(true);
    if (route) setRouteCapacityKnown(true);
    setCapacityLoading(false);
  }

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
    if (!response.ok) {
      if (["PROJECT_SOURCE_LIMIT", "PROJECT_ROUTE_LIMIT", "PROJECT_REFERENCE_BINDING_LIMIT", "PROJECT_REGISTRATION_KEY_LIMIT"].some(code => code === body.code))
        void refreshCapacity();
      throw new Error(responseError(body));
    }
    return body;
  }

  async function createSource(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !canManage || shopifyUnavailable ||
        (provider === "shopify" && !defaultDestination?.is_active)) return;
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
      };
      setSources((old) => [connection, ...old]);
      setNewSource(connection);
      setCredentialKind("source");
      setNewCredential(response.signing_secret ?? "");
      if (response.default_route)
        setRoutes((old) => [response.default_route!, ...old]);
      setSourceId(response.id);
      setPattern("*");
      setMatchPath("");
      setMatchValue("");
      setAdvanced(false);
      setSourceName("");
      setSecret("");
      setReferencePath("");
      if (sourceCapacityKnown || routeCapacityKnown) void refreshCapacity();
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
      if (sourceCapacityKnown) void refreshCapacity();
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
    if (busy || routeUnconfirmed || !canManage || !ruleFields || !selectedDestination?.is_active) return;
    setBusy(true);

    try {
      const result = await act("routes", {
        source: sourceId,
        endpoint: destinationId,
        ...ruleFields,
      });
      if (!result.id || (advanced && (!conditions || !routeConditionsMatch(conditions, result.conditions)))) {
        setRouteUnconfirmed(true);
        throw new Error("Route creation could not be confirmed. Reload before trying again.");
      }
      setRoutes((old) => [
        ...old,
        {
          id: result.id!,
          source: sourceId,
          endpoint: destinationId,
          ...ruleFields,
          is_active: true,
        },
      ]);
      setMatchPath("");
      setMatchValue("");
      setAdvanced(false);
      toast.success("Event route created.");
      if (routeCapacityKnown) void refreshCapacity();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function saveRouteConditions(event: FormEvent<HTMLFormElement>, routeId: string) {
    event.preventDefault();
    if (busy || !canManage || routeUnconfirmed || !parsedEditConditions) return;
    setBusy(true);
    try {
      const result = await act("routes/" + routeId + "/conditions", { conditions: parsedEditConditions }, "PATCH");
      if (result.id !== routeId || !routeConditionsMatch(parsedEditConditions, result.conditions)) {
        setRouteUnconfirmed(true);
        throw new Error("The route update could not be confirmed. Reload before trying again.");
      }
      setRoutes((old) => old.map((route) => route.id === routeId
        ? { ...route, conditions: parsedEditConditions } : route));
      setEditingRoute(null);
      toast.success("Route conditions saved. They take effect after the next routing sync.");
    } catch (error) {
      toast.error((error as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function createBinding(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !canManage || selected?.routing !== "reference" || !selectedDestination?.is_active) return;
    setBusy(true);

    try {
      const result = await act("bindings", {
        source: sourceId,
        endpoint: destinationId,
        reference,
      });
      if (!result.id) throw new Error("No binding was returned.");
      setBindings((old) => old.some(item => item.id === result.id) ? old : [
        ...old,
        {
          id: result.id!,
          source: sourceId,
          endpoint: destinationId,
          reference,
        },
      ]);
      setReference("");
      if (bindingCapacityKnown) void refreshCapacity();
      toast.success("Reference registered for this source.");
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function issueKey(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !canManage || selected?.routing !== "reference" || !selectedDestination?.is_active) return;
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
      if (registrationCapacityKnown) void refreshCapacity();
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
      if (registrationCapacityKnown) void refreshCapacity();
      toast.success("Registration key revoked.");
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }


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
      "Use your Shopify app signing secret. After saving, allow up to one minute for the connection to synchronize, then send a test webhook.",
  };
  return (
    <div className="workspace-panels">
      {(sourceCapacityKnown || routeCapacityKnown || bindingCapacityKnown || registrationCapacityKnown) && (
        <section className="workspace-card" aria-labelledby="ingress-capacity-heading">
          <div className="workspace-card-head">
            <h2 id="ingress-capacity-heading">Incoming capacity</h2>
            <button type="button" className="workspace-button workspace-button-alt"
              disabled={capacityLoading || busy || Boolean(newCredential)} onClick={() => void refreshCapacity()}>
              Refresh usage
            </button>
          </div>
          <div role="status">
            {sourceCapacityKnown && <p>Active sources: {capacityLoading ? "Refreshing…" : sourceCapacity ? `${sourceCapacity.active} of ${sourceCapacity.limit} · ${Math.max(0, sourceCapacity.limit - sourceCapacity.active)} remaining` : "Capacity unavailable"}</p>}
            {routeCapacityKnown && <p>Active event routes: {capacityLoading ? "Refreshing…" : routeCapacity ? `${routeCapacity.active} of ${routeCapacity.limit} · ${Math.max(0, routeCapacity.limit - routeCapacity.active)} remaining` : "Capacity unavailable"}</p>}
          </div>
          <div role="status">
            {bindingCapacityKnown && <p>Stored reference bindings: {capacityLoading ? "Refreshing…" : bindingCapacity ? `${bindingCapacity.active} of ${bindingCapacity.limit} · ${Math.max(0, bindingCapacity.limit - bindingCapacity.active)} remaining` : "Capacity unavailable"}</p>}
            {registrationCapacityKnown && <p>Active unexpired registration keys: {capacityLoading ? "Refreshing…" : registrationCapacity ? `${registrationCapacity.active} of ${registrationCapacity.limit} · ${Math.max(0, registrationCapacity.limit - registrationCapacity.active)} remaining` : "Capacity unavailable"}</p>}
          </div>
          <p>Reference retries do not use another slot. Expired or revoked registration credentials release their slots.</p>
          <p>Creating a connection with a default destination also uses a route slot. An inactive Stripe connection requires an active source slot when you configure its provider secret.</p>
        </section>
      )}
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
              {destinationPage.count > 0
                ? destinationPage.count + " configured"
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
                    <small>{description}</small>
                  </span>
                </label>
              ))}
            </fieldset>
            {shopifyUnavailable ? (
              <div className="incoming-provider-hint md:col-span-2" role="status">
                <p>Shopify setup isn’t available for this project yet. When it’s available, Hookstride provides the webhook URL.</p>
                <Link href="/integrations" className="guide-link">View integration requirements</Link>
              </div>
            ) : <>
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
              <div className="min-w-0">
                <IncomingDestinationPicker projectId={projectId} initial={destinationPage}
                  label={provider === "shopify" ? "Default destination" : "Default destination (optional)"}
                  placeholder={provider === "shopify" ? "Choose an active destination" : "No default — only events matching your rules"}
                  required={provider === "shopify"} disabled={busy}
                  selected={defaultDestination} onSelect={setDefaultDestination} />
                {provider !== "shopify" && (
                  <span className="workspace-muted text-sm">Leave empty to forward only matching events. Add your event rules below after creating the source.</span>
                )}
                {destinationPage.count === 0 && (
                  <Link href={"/dashboard/projects/" + projectId + "/destinations"} className="guide-link text-sm">Add a destination first →</Link>
                )}
              </div>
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
            </>}
            <button className="btn md:col-span-2" disabled={busy || shopifyUnavailable}>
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
      <section className={`workspace-card ${styles.compactCard}`} id="incoming-destination">
        <p className="incoming-section-label">STEP 02 · SELECT RECEIVER</p>
        <h2>Choose where events go</h2>
        {destinationPage.count === 0 && (
          <div className="incoming-caution">
            No active destinations yet.{" "}
            <Link href={"/dashboard/projects/" + projectId + "/destinations"}>
              Add a destination →
            </Link>
          </div>
        )}
        {canManage && (
          <div id="incoming-routing" className={`incoming-routing-controls ${styles.routingControls}`}>
            <p className="incoming-section-label">
              STEP 03 · ROUTE VERIFIED EVENTS
            </p>
            <h3>Configure routing</h3>
            <div className={styles.routingSelectors}>
              <label>
                <span className="mb-2 block text-sm">Source</span>
                <select
                  className="field"
                  value={sourceId}
                  disabled={busy}
                  onChange={(e) => {
                    setSourceId(e.target.value);
                    setPattern("*");
                    setMatchPath("");
                    setMatchValue("");
                    setAdvanced(false);
                  }}
                >
                  <option value="">Select a source</option>
                  {sources.map((src) => (
                    <option value={src.id} key={src.id}>
                      {src.name} ({src.routing})
                    </option>
                  ))}
                </select>
              </label>
              <IncomingDestinationPicker projectId={projectId} initial={destinationPage}
                label="Destination" placeholder="Select a destination" disabled={busy}
                selected={selectedDestination} onSelect={setSelectedDestination} />
            </div>
            {routeMode !== "unavailable" && (
              <form onSubmit={createRoute} className={styles.routeForm}>
                <div className={`${styles.routeFields} ${routeMode === "conditional" && !advanced ? styles.conditionFields : ""}`}>
                  <label className={styles.routeField}>
                    <span>Event pattern</span>
                    {routeMode === "shopify" ? (
                      <select className="field" value={pattern} disabled={busy} onChange={e => setPattern(e.target.value)}>
                        <option value="*">All verified events</option>
                        <option value="shopify.event">Shopify events</option>
                      </select>
                    ) : (
                      <input className="field" required maxLength={160} value={pattern} disabled={busy}
                        onChange={e => setPattern(e.target.value)} placeholder="task.* or sensor.*" />
                    )}
                  </label>
                  {routeMode === "conditional" && !advanced && <>
                    <label className={styles.routeField}>
                      <span>Match JSON path (optional)</span>
                      <input className="field" value={matchPath} maxLength={160}
                        onChange={(e) => setMatchPath(e.target.value)} placeholder="data.status" />
                    </label>
                    <label className={styles.routeField}>
                      <span>Match value</span>
                      <input className="field" value={matchValue} maxLength={255}
                        onChange={(e) => setMatchValue(e.target.value)} placeholder="confirmed" />
                    </label>
                  </>}
                  {(!advanced || !advancedAvailable) && (
                    <button type="submit" className={`workspace-button ${styles.routeSubmit}`}
                      disabled={busy || routeUnconfirmed || !destinationId || !ruleFields}>
                      Add event route
                    </button>
                  )}
                </div>
                {advancedAvailable && <label className="flex gap-2 items-center">
                  <input type="checkbox" checked={advanced} disabled={busy} onChange={e => setAdvanced(e.target.checked)} />
                  Use advanced conditions
                </label>}
                {advanced && advancedAvailable && <>
                  <label className={styles.routeField}>
                    <span>Conditions (JSON)</span>
                    <textarea className="field w-full font-mono" rows={5} maxLength={4096} value={conditionText} disabled={busy}
                      onChange={e => setConditionText(e.target.value)} />
                    <span className="workspace-muted text-sm">Combine 1–5 rules using all (every rule) or any (at least one). Use eq for typed equality and exists for field presence. For example, match data.status to paid and require data.id. Use dotted object paths; do not combine with the legacy selector.</span>
                    {!conditions && <p role="status">Enter valid conditions before creating a route.</p>}
                  </label>
                  <button type="submit" className={`workspace-button ${styles.routeSubmit}`}
                    disabled={busy || routeUnconfirmed || !destinationId || !ruleFields}>
                    Add event route
                  </button>
                </>}
                {routeMode !== "conditional" && !advancedAvailable && <p className="workspace-muted text-sm">This connection currently routes by event type. JSON field matching is not available for this source.</p>}
                {routeMode === "shopify" && advancedAvailable && <p className="workspace-muted text-sm">Shopify conditions use fields in the signed JSON body, not topic headers. To restrict the default destination, edit its existing rule below.</p>}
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
              {routes.map((r) => {
                const routeSource = sources.find((source) => source.id === r.source);
                const editable = canManage && r.is_active && !r.match_path && !r.match_value &&
                  routeSource?.runtime === "go" && advancedRouteAvailable(routeSource);
                const hasConditions = r.conditions && typeof r.conditions === "object" &&
                  Object.keys(r.conditions).length > 0;
                return (
                <tr key={r.id}>
                  <td>
                    {routeSource?.name || r.source}
                  </td>
                  <td>
                    {[selectedDestination, defaultDestination, ...destinations].find((d) => d?.id === r.endpoint)?.name ||
                      r.endpoint}
                  </td>
                  <td>
                    {r.event_pattern}
                    {hasConditions ? <details><summary>Advanced conditions</summary><pre className="whitespace-pre-wrap break-all">{JSON.stringify(r.conditions, null, 2)}</pre></details> : null}
                    {editable && (editingRoute === r.id ? (
                      <form onSubmit={(event) => saveRouteConditions(event, r.id)} className="mt-3 space-y-2">
                        <label className="block">
                          <span className="mb-2 block text-sm">Conditions (JSON)</span>
                          <textarea className="field w-full font-mono" rows={5} maxLength={4096}
                            value={editedConditionText} disabled={busy}
                            onChange={(event) => setEditedConditionText(event.target.value)} />
                        </label>
                        <button type="submit" className="workspace-button" disabled={busy || routeUnconfirmed || !parsedEditConditions}>
                          Save conditions
                        </button>
                        <button type="button" className="workspace-button ml-2" disabled={busy} onClick={() => setEditingRoute(null)}>
                          Cancel
                        </button>
                      </form>
                    ) : (
                      <button type="button" className="workspace-button mt-2 block" disabled={busy || routeUnconfirmed}
                        onClick={() => {
                          setEditedConditionText(hasConditions ? JSON.stringify(r.conditions, null, 2) : "");
                          setEditingRoute(r.id);
                        }}>
                        {hasConditions ? "Edit conditions" : "Add conditions"}
                      </button>
                    ))}
                  </td>
                </tr>
                );
              })}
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
                    {[selectedDestination, defaultDestination, ...destinations].find((d) => d?.id === b.endpoint)?.name ||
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
