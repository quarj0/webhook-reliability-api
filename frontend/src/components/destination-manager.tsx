"use client";
import { CopyIconButton } from "@/components/copy-icon-button";

import toast from "react-hot-toast";

import { FormEvent, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Eye, Pause, Play, Plus, Send } from "lucide-react";
import { DestinationInventoryCard, DestinationInventoryCards, DestinationInventoryHeader, DestinationInventoryMetric, destinationRegisterClass, destinationCardActionClass } from "@/components/destination-inventory-layout";

import { DestinationSetupContract } from "@/components/destination-setup-contract";
import { DestinationTestStep } from "@/components/destination-test-step";
import { ProjectRecoverySettings } from "@/components/project-recovery-settings";
import { DashboardRecoveryBadge } from "@/components/dashboard-recovery-policy";
import type { RecoverySettings } from "@/lib/project-recovery";
import { DestinationRegistrationDialog } from "@/components/destination-registration-dialog";
import { DestinationCreateForm } from "@/components/destination-create-form";
import { DESTINATION_PAGE_SIZE, destinationPageCount, showDestinationNavigation, parseDestinationCapacity, type DestinationCapacity } from "@/lib/destination-pages";
import type { Destination } from "@/lib/types";
import { OneTimeSecretModal } from "@/components/one-time-secret-modal";

const cardAction = destinationCardActionClass();

type SecretResponse = {
  destination?: Destination;
  signing_secret?: string;
  detail?: string;
};
type Feedback = { detail?: string; [key: string]: unknown };
function errorMessage(body: Feedback, fallback: string) {
  const detail = body.detail;
  if (typeof detail === "string") return detail;
  const first = Object.values(body)
    .flat()
    .find((value) => typeof value === "string");
  return typeof first === "string" ? first : fallback;
}

export function DestinationManager({
  projectId,
  initial,
  pagination,
  initialCapacity = null,
  canManage,
  reachabilityAvailable,
  reachabilityRequired,
  atomicContractAvailable = false,
  transformationsAvailable,
  recoveryHealthAvailable = false,
  recovery = null,
  apiOrigin,
}: {
  projectId: string;
  initial: Destination[];
  pagination?: { page: number; count: number };
  initialCapacity?: DestinationCapacity | null;
  canManage: boolean;
  reachabilityAvailable?: boolean;
  reachabilityRequired?: boolean;
  atomicContractAvailable?: boolean;
  transformationsAvailable?: boolean;
  recoveryHealthAvailable?: boolean;
  recovery?: RecoverySettings | null;
  apiOrigin: string | null;
}) {
  const [items, setItems] = useState(initial);
  const [capacity, setCapacity] = useState(initialCapacity);
  const [capacityKnown, setCapacityKnown] = useState(initialCapacity !== null);
  const [capacityLoading, setCapacityLoading] = useState(false);
  const capacityGeneration = useRef(0);
  const [total, setTotal] = useState(pagination?.count ?? initial.length);
  const [creating, setCreating] = useState(false);
  const [createDialogOpen, setCreateDialogOpen] = useState(false);
  const [createUnconfirmed, setCreateUnconfirmed] = useState(false);
  const currentPage = pagination?.page ?? 1;
  const pageCount = destinationPageCount(total);
  const [secret, setSecret] = useState("");
  const [testing, setTesting] = useState<Destination | null>(null);
  const [configuring, setConfiguring] = useState<Destination | null>(null);
  const [drafts, setDrafts] = useState<Record<string, {name: string; url: string}>>({});
  type RowAction = "edit" | "pause" | "resume" | "delete" | "rotate";
  const pendingRows = useRef(new Map<string, RowAction>());
  const [rowActions, setRowActions] = useState<Record<string, RowAction>>({});
  const createPending = useRef(false);
  const anyPending = Object.keys(rowActions).length > 0;
  const hasDrafts = Object.keys(drafts).length > 0;
  const credentialPending = Object.values(rowActions).includes("rotate");
  const workflowLocked = creating || Boolean(secret || testing || configuring);

  function beginRow(id: string, action: RowAction) {
    if (workflowLocked || createPending.current || pendingRows.current.has(id)) return false;
    if (action === "rotate" && [...pendingRows.current.values()].includes("rotate")) return false;
    pendingRows.current.set(id, action);
    setRowActions(previous => ({...previous, [id]: action}));
    return true;
  }

  function endRow(id: string) {
    pendingRows.current.delete(id);
    setRowActions(previous => {
      const next = {...previous};
      delete next[id];
      return next;
    });
  }

  function closeDraft(id: string) {
    setDrafts(previous => {
      const next = {...previous};
      delete next[id];
      return next;
    });
  }
  const sampleDestination = items.find((item) => item.is_active);
  const base = "/api/projects/" + projectId + "/destinations";
  const dashboardRoot = "/dashboard/projects/" + projectId + "/destinations";
  const navigationLocked = workflowLocked || anyPending || hasDrafts;

  const canRegister = canManage && !navigationLocked && !createUnconfirmed;
  const registerHere = currentPage === 1;
  useEffect(() => {
    if (!canRegister || !registerHere) return;
    const openAnchor = () => {
      if (window.location.hash === "#first-destination") setCreateDialogOpen(true);
    };
    const frame = window.requestAnimationFrame(openAnchor);
    window.addEventListener("hashchange", openAnchor);
    return () => {
      window.cancelAnimationFrame(frame);
      window.removeEventListener("hashchange", openAnchor);
    };
  }, [canRegister, registerHere]);

  function closeRegistration() {
    if (window.location.hash === "#first-destination")
      window.history.replaceState(window.history.state, "", window.location.pathname + window.location.search);
    setCreateDialogOpen(false);
  }

  function cancelRegistration() {
    if (!createPending.current) closeRegistration();
  }

  async function refreshCapacity() {
    const generation = ++capacityGeneration.current;
    setCapacity(null);
    setCapacityLoading(true);
    try {
      const response = await fetch(base + "/?page=1", {
        cache: "no-store",
        signal: AbortSignal.timeout(5000),
      });
      if (generation !== capacityGeneration.current || !response.ok) return;
      const next = parseDestinationCapacity(response.headers);
      setCapacity(next);
      if (next) setCapacityKnown(true);
    } catch {
      // The backend remains authoritative; do not invent a count.
    } finally {
      if (generation === capacityGeneration.current) setCapacityLoading(false);
    }
  }

  function startEdit(item: Destination) {
    if (workflowLocked || createPending.current || pendingRows.current.has(item.id)) return;
    setDrafts(previous => ({...previous, [item.id]: {name: item.name, url: item.url}}));
  }

  async function saveEdit(
    event: FormEvent<HTMLFormElement>,
    item: Destination,
  ) {
    event.preventDefault();
    const draft = drafts[item.id];
    if (!draft) return;
    const newName = draft.name.trim();
    const newUrl = draft.url.trim();
    if (!newName || !newUrl.startsWith("https://")) {
      toast.error("Enter a name and a valid HTTPS destination URL.");
      return;
    }
    if (newName === item.name && newUrl === item.url) {
      closeDraft(item.id);
      return;
    }
    if (!beginRow(item.id, "edit")) return;
    try {
      const response = await fetch(base + "/" + item.id, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: newName, url: newUrl }),
      });
      const data = (await response.json()) as Destination & Feedback;
      if (!response.ok || !data.id) {
        toast.error(errorMessage(data, "Could not update destination."));
        return;
      }
      setItems((previous) =>
        previous.map((current) => (current.id === item.id ? data : current)),
      );
      closeDraft(item.id);
      toast.success("Destination updated.");
    } catch {
      toast.error("Could not connect to the destination service.");
    } finally {
      endRow(item.id);
    }
  }

  async function remove(item: Destination) {
    if (workflowLocked || createPending.current || pendingRows.current.has(item.id) || drafts[item.id]) return;
    if (
      !window.confirm(
        `Delete "${item.name}"? This cannot be undone. Destinations with delivery history or routing references cannot be deleted; pause them instead.`,
      )
    )
      return;
    if (!beginRow(item.id, "delete")) return;
    try {
      const response = await fetch(base + "/" + item.id, {
        method: "DELETE",
      });
      if (response.status !== 204) {
        const data = (await response.json()) as Feedback;
        toast.error(errorMessage(data, "Could not delete destination."));
        return;
      }
      setItems((previous) =>
        previous.filter((current) => current.id !== item.id),
      );
      setTotal(count => Math.max(0, count - 1));
      closeDraft(item.id);
      toast.success("Destination deleted.");
      if (capacityKnown) void refreshCapacity();
    } catch {
      toast.error("Could not connect to the destination service.");
    } finally {
      endRow(item.id);
    }
  }

  async function toggle(item: Destination) {
    if (drafts[item.id] || !beginRow(item.id, item.is_active ? "pause" : "resume")) return;
    try {
      const response = await fetch(base + "/" + item.id, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ is_active: !item.is_active }),
      });
      const data = (await response.json()) as Destination & Feedback;
      if (!response.ok || !data.id) {
        toast.error(errorMessage(data, "Could not update destination."));
        if (data.code === "PROJECT_DESTINATION_LIMIT" || capacityKnown) void refreshCapacity();
        return;
      }
      setItems((items) =>
        items.map((current) => (current.id === item.id ? data : current)),
      );
      toast.success(
        item.is_active ? "Destination paused." : "Destination activated.",
      );
      if (capacityKnown) void refreshCapacity();
    } catch {
      toast.error("Could not connect to the destination service.");
    } finally {
      endRow(item.id);
    }
  }

  async function rotate(item: Destination) {
    if (workflowLocked || createPending.current || pendingRows.current.has(item.id) ||
      drafts[item.id] || [...pendingRows.current.values()].includes("rotate")) return;
    if (
      !window.confirm(
        "Rotate the signing secret? The old secret will stop verifying deliveries.",
      )
    )
      return;
    if (!beginRow(item.id, "rotate")) return;
    try {
      const response = await fetch(base + "/" + item.id + "/rotate-secret", {
        method: "POST",
      });
      const data = (await response.json()) as SecretResponse;
      if (!response.ok || !data.signing_secret) {
        toast.error(errorMessage(data, "Could not rotate secret."));
        return;
      }
      setSecret(data.signing_secret);
      toast.success(
        "Secret rotated. Update your receiver's verification secret.",
      );
    } catch {
      toast.error("Could not connect to the destination service.");
    } finally {
      endRow(item.id);
    }
  }

  return (
    <div className="workspace-panels">
      {secret && (
        <OneTimeSecretModal
          secret={secret}
          title="Save your signing secret"
          description={configuring ? "Step 02: save this one-time signing secret in your receiving backend. Select Done to configure delivery." : "This secret is shown only once. Store it in your receiving backend, never your frontend."}
          copyLabel="Copy secret"
          onDone={() => setSecret("")}
        />
      )}
      {capacityKnown && (
        <section className="workspace-card" aria-labelledby="destination-capacity-heading">
          <div className="workspace-card-head">
            <h2 id="destination-capacity-heading">Active destination capacity</h2>
            <button type="button" className="workspace-button workspace-button-alt"
              disabled={capacityLoading || navigationLocked} onClick={() => void refreshCapacity()}>
              Refresh usage
            </button>
          </div>
          <p role="status">
            {capacityLoading ? "Refreshing capacity…" : capacity
              ? capacity.active + " of " + capacity.limit + " active destinations"
              : "Capacity unavailable. Refresh to check your current allowance."}
          </p>
          {capacity && <p>
            {capacity.active >= capacity.limit
              ? "No active slots remain. Pause a destination before adding or resuming another."
              : (capacity.limit - capacity.active) + " active slots available."}
            {" "}Editing and rotating secrets do not use additional slots.
          </p>}
        </section>
      )}
      {canManage && currentPage === 1 && <div id="first-destination" className="scroll-mt-24" />}
      {canManage && registerHere && createDialogOpen && (
        <DestinationRegistrationDialog wide busy={creating} onCancel={cancelRegistration}>
          <DestinationCreateForm
            projectId={projectId}
            reachabilityAvailable={reachabilityAvailable}
            reachabilityRequired={reachabilityRequired}
            atomicContractAvailable={atomicContractAvailable}
            recovery={recovery}
            transformationsAvailable={transformationsAvailable}
            interactionLocked={navigationLocked || createUnconfirmed}
            onCancel={cancelRegistration}
            beginCreate={() => {
              if (createPending.current || pendingRows.current.size || navigationLocked || createUnconfirmed) return false;
              createPending.current = true;
              return true;
            }}
            onBusyChange={setCreating}
            onCreateSettled={knownOutcome => {
              createPending.current = false;
              if (!knownOutcome) setCreateUnconfirmed(true);
            }}
            onCreated={(destination, signingSecret, contractReady) => {
              closeRegistration();
              // Defensive reset: an inserted row may evict the last edited row.
              setDrafts({});
              if (contractReady) setTesting(destination);
              else setConfiguring(destination);
              setItems((previous) => {
                const updated = [destination, ...previous.filter(item => item.id !== destination.id)];
                return pagination ? updated.slice(0, DESTINATION_PAGE_SIZE) : updated;
              });
              setTotal(count => count + 1);
              setSecret(signingSecret);
              if (capacityKnown) void refreshCapacity();
            }}
          />
        </DestinationRegistrationDialog>
      )}
      {configuring && !secret && (
        <DestinationSetupContract key={configuring.id} projectId={projectId} destination={configuring}
          transformationsAvailable={transformationsAvailable}
          onContinue={() => { setTesting(configuring); setConfiguring(null); }}
          onFinishLater={() => setConfiguring(null)} />
      )}
      {testing && !secret && (
        <DestinationTestStep
          key={testing.id}
          projectId={projectId}
          destination={testing}
          onDone={() => setTesting(null)}
        />
      )}
      <section
        className="workspace-card destination-list-section"
        aria-labelledby="destinations-heading"
      >
        <h2 id="destinations-heading">Your destinations</h2>
        <DestinationInventoryHeader
          summary={capacity ? <>Using <strong className="font-mono">{capacity.active}</strong> of <span className="font-mono">{capacity.limit}</span> active destinations</> :
            <><strong className="destination-count">{total}</strong> {total === 1 ? "destination" : "destinations"}</>}
          action={canManage ? registerHere || !canRegister ?
            <button type="button" className={destinationRegisterClass} disabled={!canRegister}
              aria-haspopup="dialog" onClick={() => setCreateDialogOpen(true)}>
              <Plus className="size-3.5" aria-hidden="true" /> Register Destination
            </button> : <Link href={dashboardRoot + "#first-destination"} className={destinationRegisterClass}>
              <Plus className="size-3.5" aria-hidden="true" /> Register Destination
            </Link> : undefined}
        />
        {createUnconfirmed && <p role="alert">
          Destination creation could not be confirmed. <button type="button" className="workspace-back" onClick={() => window.location.reload()}>Reload destinations</button> before trying again.
        </p>}
        {items.length ? (
          <DestinationInventoryCards>
            {items.map(item => {
              const action = rowActions[item.id];
              const draft = drafts[item.id];
              const rowLocked = workflowLocked || Boolean(action);
              const mutationLocked = rowLocked || Boolean(draft);
              return <DestinationInventoryCard key={item.id} name={item.name} url={item.url} reference={item.id} busy={Boolean(action)}
                status={<span className="destination-status" data-active={item.is_active}>{item.is_active ? "Active" : "Paused"}</span>}
                actions={<div className="flex flex-wrap items-center gap-2">
                  <Link
                    className={cardAction}
                    aria-disabled={navigationLocked}
                    onClick={event => { if (navigationLocked) event.preventDefault(); }}
                    href={dashboardRoot + "/" + item.id}
                  >
                    Details
                  </Link>
                  <Link
                    className={cardAction}
                    aria-disabled={navigationLocked}
                    onClick={event => { if (navigationLocked) event.preventDefault(); }}
                    href={
                      "/dashboard/projects/" +
                      projectId +
                      "/destinations/" +
                      item.id +
                      "/delivery"
                    }
                  >
                    Delivery settings ↗
                  </Link>
                  {recoveryHealthAvailable ? (
                    <Link
                      className={cardAction}
                      aria-disabled={navigationLocked}
                      onClick={event => { if (navigationLocked) event.preventDefault(); }}
                      href={`/dashboard/projects/${projectId}/destinations/${item.id}/health`}
                    >
                      Recovery health ↗
                    </Link>
                  ) : <button type="button" className={cardAction} disabled title="Recovery health is unavailable">Recovery health</button>}
                  {canManage && (
                    <>
                      {item.is_active && (
                        <button
                          type="button"
                          className={cardAction}
                          disabled={navigationLocked}
                          onClick={() => { if (!pendingRows.current.size && !createPending.current && !navigationLocked) setTesting(item); }}
                        >
                          <Send className="size-3 text-indigo-500" aria-hidden="true" /> Test receiver
                        </button>
                      )}
                      <button
                        type="button"
                        className={cardAction}
                        disabled={rowLocked}
                        aria-expanded={Boolean(draft)}
                        onClick={() => draft ? closeDraft(item.id) : startEdit(item)}
                      >
                        {action === "edit" ? "Saving…" : draft ? "Cancel edit" : "Edit"}
                      </button>
                      <button
                        type="button"
                        className={cardAction}
                        disabled={mutationLocked}
                        onClick={() => void toggle(item)}
                      >
                        {item.is_active ? <Pause className="size-3 text-amber-600" aria-hidden="true" /> : <Play className="size-3 text-emerald-600" aria-hidden="true" />}
                        {action === "pause" ? "Pausing…" : action === "resume" ? "Resuming…" : item.is_active ? "Pause" : "Resume"}
                      </button>
                      <button
                        type="button"
                        className={cardAction + " text-red-700 [html[data-theme=dark]_&]:text-red-300"}
                        disabled={mutationLocked || credentialPending}
                        onClick={() => void rotate(item)}
                      >
                        {action === "rotate" ? "Rotating…" : "Rotate secret"}
                      </button>
                      <button
                        type="button"
                        className={cardAction + " text-red-700 [html[data-theme=dark]_&]:text-red-300"}
                        disabled={mutationLocked}
                        onClick={() => void remove(item)}
                      >
                        {action === "delete" ? "Deleting…" : "Delete"}
                      </button>
                    </>
                  )}
                </div>}
                metrics={<>
                  <DestinationInventoryMetric label="Success / Latency">Unavailable</DestinationInventoryMetric>
                  <DestinationInventoryMetric label="Rate & Concurrency">Unavailable</DestinationInventoryMetric>
                  <DestinationInventoryMetric label="Queue">{recoveryHealthAvailable ? "See recovery health" : "Unavailable"}</DestinationInventoryMetric>
                  <DestinationInventoryMetric label="HMAC Signing Secret"
                    controls={<button type="button" title="Existing signing secret cannot be revealed" aria-label="Reveal signing secret unavailable" disabled className="opacity-50"><Eye className="size-3.5" aria-hidden="true" /></button>}>
                    One-time reveal
                  </DestinationInventoryMetric>
                </>}
              >
                {recovery?.destinations.some(row => row.id === item.id) ?
                  <ProjectRecoverySettings projectId={projectId} initial={recovery} destinationId={item.id}
                    canManage={canManage && !mutationLocked} compact active={item.is_active} />
                  : <div className="hs-recovery-inline">
                    <DashboardRecoveryBadge state={recovery && typeof item.auto_replay_enabled === "boolean"
                      ? { ...recovery, destinations: [{ id: item.id, name: item.name, active: item.is_active,
                        enabled: item.auto_replay_enabled, effective: item.is_active && item.auto_replay_enabled && recovery.available }] }
                      : recovery} destinationId={item.id} active={item.is_active} />
                  </div>}
                {canManage && draft && <form
                    className="workspace-form-grid destination-edit-form"
                    onSubmit={(event) => void saveEdit(event, item)}
                    aria-label={`Edit ${item.name}`}
                  >
                    <label className="workspace-field">
                      <span>Destination name</span>
                      <input
                        required
                        maxLength={120}
                        value={draft.name}
                        disabled={rowLocked}
                        onChange={event => {
                          const name = event.target.value;
                          setDrafts(previous => previous[item.id] ? {...previous, [item.id]: {...previous[item.id], name}} : previous);
                        }}
                      />
                    </label>
                    <label className="workspace-field">
                      <span>HTTPS webhook URL</span>
                      <input
                        required
                        type="url"
                        maxLength={500}
                        value={draft.url}
                        disabled={rowLocked}
                        onChange={event => {
                          const url = event.target.value;
                          setDrafts(previous => previous[item.id] ? {...previous, [item.id]: {...previous[item.id], url}} : previous);
                        }}
                      />
                    </label>
                    <div className="workspace-actions workspace-full">
                      <button
                        className="workspace-button"
                        disabled={rowLocked}
                        type="submit"
                      >
                        {action === "edit" ? "Saving…" : "Save changes"}
                      </button>
                      <button
                        className="workspace-button workspace-button-alt"
                        disabled={rowLocked}
                        type="button"
                        onClick={() => closeDraft(item.id)}
                      >
                        Cancel
                      </button>
                    </div>
                    <p className="workspace-muted workspace-full destination-edit-help">
                      Changes apply to future deliveries. Existing
                      attempts stay in history.
                    </p>
                  </form>}
              </DestinationInventoryCard>;
            })}
          </DestinationInventoryCards>
        ) : (
          <div className="workspace-empty">
            <p>{total === 0 ? "No destinations yet." : "No destinations on this page. Refresh the list or return to the previous page."}</p>
            {total === 0 && canManage && currentPage === 1 && (
              <button type="button" disabled={!canRegister} className="workspace-back" onClick={() => setCreateDialogOpen(true)}>Add your first destination</button>
            )}
          </div>
        )}
        {pagination && showDestinationNavigation(currentPage, total, items.length) && (
          <nav aria-label="Destination pagination" className="workspace-actions mt-4 flex flex-wrap items-center gap-2">
            <span className="workspace-muted text-sm" aria-live="polite">
              Page {currentPage} of {Math.max(currentPage, pageCount)} · {items.length} shown
            </span>
            {currentPage > 1 && !navigationLocked && (
              <Link prefetch={false} className="workspace-button workspace-button-alt" href={`${dashboardRoot}?page=${currentPage - 1}`}>Previous</Link>
            )}
            {currentPage < pageCount && !navigationLocked && (
              <Link prefetch={false} className="workspace-button workspace-button-alt" href={`${dashboardRoot}?page=${currentPage + 1}`}>Next</Link>
            )}
            {currentPage > 1 && canManage && !navigationLocked && (
              <Link prefetch={false} className="workspace-button workspace-button-alt" href={dashboardRoot + "#first-destination"}>Add a destination</Link>
            )}
            <button type="button" className="workspace-button workspace-button-alt" disabled={navigationLocked} onClick={() => window.location.reload()}>Refresh list</button>
            {navigationLocked && <span className="workspace-muted text-sm">Finish the current action before changing pages.</span>}
          </nav>
        )}
      </section>
      {sampleDestination && apiOrigin && !testing && !configuring && (
        <DestinationTestExample
          apiOrigin={apiOrigin}
          destinationId={sampleDestination.id}
        />
      )}
    </div>
  );
}

function DestinationTestExample({
  apiOrigin,
  destinationId,
}: {
  apiOrigin: string;
  destinationId: string;
}) {
  const integrationCode = [
    "curl -X POST '" + apiOrigin + "/api/v1/events/' \\",
    '  -H "Authorization: Bearer $HOOKSTRIDE_API_KEY" \\',
    '  -H "Content-Type: application/json" \\',
    '  -H "Idempotency-Key: task-T-104-updated" \\',
    '  -d \'{"endpoint":"' +
      destinationId +
      '","event_type":"task.updated","payload":{"task_id":"T-104","status":"done"}}\'',
  ].join("\n");
  return (
    <section className="integration-card" id="integration">
      <div className="integration-head">
        <div>
          <span className="kicker">INTEGRATION</span>
          <h2>Send a test event</h2>
        </div>
      </div>
      <div className="example-window">
        <div className="code-topline">
          <span>
            <i />
            <i />
            <i /> TERMINAL / CURL
          </span>
          <CopyIconButton value={integrationCode} label="Copy code"/>
        </div>
        <pre id="integration-code">
          <code>{integrationCode}</code>
        </pre>
      </div>
      <p className="code-caption">
        Set <code>HOOKSTRIDE_API_KEY</code> in your backend environment.
      </p>
    </section>
  );
}
