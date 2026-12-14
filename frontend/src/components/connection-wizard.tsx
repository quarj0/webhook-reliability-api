"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { DestinationCreateForm } from "@/components/destination-create-form";
import { IncomingDestinationPicker } from "@/components/incoming-destination-picker";
import { IncomingTestGuide } from "@/components/incoming-test-guide";
import { OneTimeSecretModal } from "@/components/one-time-secret-modal";
import { parseEventPage, readActivity } from "@/lib/activity-read";
import {
  incomingProviders, knownCreationRejection, readWizardSource, type WizardProvider,
} from "@/lib/connection-wizard-contract";
import type { IngressCapacity } from "@/lib/ingress-capacity";
import type { DeliveryEvent, Destination, PageResult } from "@/lib/types";
import styles from "./connection-wizard.module.css";

type Props = {
  projectId: string;
  destinations: PageResult<Destination>;
  shopifyAvailable: boolean;
  goCustom: boolean;
  sourceCapacity: IngressCapacity | null;
  routeCapacity: IngressCapacity | null;
  legacyIngestOrigin?: string;
  reachabilityAvailable?: boolean;
  reachabilityRequired?: boolean;
  atomicContractAvailable?: boolean;
  transformationsAvailable?: boolean;
};
type Created = NonNullable<ReturnType<typeof readWizardSource>>;
const stepNames = ["Source", "Destination", "Routing", "Test"];
const full = (capacity: IngressCapacity | null) => capacity !== null && capacity.active >= capacity.limit;

export function ConnectionWizard(props: Props) {
  const { projectId, destinations, shopifyAvailable, goCustom, sourceCapacity, routeCapacity, legacyIngestOrigin } = props;
  const projectRoot = "/dashboard/projects/" + projectId;
  const incoming = projectRoot + "/incoming";
  const marker = "hookstride:incoming-create-pending:" + projectId;
  const destinationMarker = "hookstride:destination-create-pending:" + projectId;
  const [step, setStep] = useState(1);
  const [provider, setProvider] = useState<WizardProvider>("custom");
  const [name, setName] = useState("");
  const [secret, setSecret] = useState("");
  const [destination, setDestination] = useState<Destination>();
  const [showDestinationForm, setShowDestinationForm] = useState(false);
  const [destinationWrite, setDestinationWrite] = useState<"idle" | "pending" | "unconfirmed">("idle");
  const destinationPending = useRef(false);
  const [destinationSecret, setDestinationSecret] = useState("");
  const [created, setCreated] = useState<Created>();
  const [sourceSecret, setSourceSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [restore, setRestore] = useState(false);
  const [unknown, setUnknown] = useState(false);
  const [error, setError] = useState("");
  const [delivery, setDelivery] = useState<DeliveryEvent>();
  const [monitorError, setMonitorError] = useState(false);
  const [monitoring, setMonitoring] = useState(false);
  const [checked, setChecked] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const wrote = useRef(false);
  const pending = useRef(false);
  const monitorRequest = useRef<AbortController | null>(null);

  useEffect(() => {
    try {
      if (sessionStorage.getItem(marker)) setRestore(true);
    } catch {
      setRestore(true);
    }
    try {
      if (sessionStorage.getItem(destinationMarker)) setDestinationWrite("unconfirmed");
    } catch {
      setDestinationWrite("unconfirmed");
    }
    setChecked(true);
    return () => monitorRequest.current?.abort();
  }, [marker, destinationMarker]);

  function beginDestinationCreate() {
    if (!checked || destinationPending.current || destinationWrite !== "idle") return false;
    try {
      if (sessionStorage.getItem(destinationMarker)) throw new Error("pending");
      sessionStorage.setItem(destinationMarker, "pending");
    } catch {
      setDestinationWrite("unconfirmed");
      return false;
    }
    destinationPending.current = true;
    setDestinationWrite("pending");
    return true;
  }

  function settleDestinationCreate(knownOutcome: boolean) {
    destinationPending.current = false;
    if (knownOutcome) {
      try {
        sessionStorage.removeItem(destinationMarker);
        setDestinationWrite("idle");
        return;
      } catch { /* Keep the fail-closed state. */ }
    }
    setDestinationWrite("unconfirmed");
  }

  function go(next: number) {
    setStep(next);
    setError("");
    requestAnimationFrame(() => heading.current?.focus());
  }

  const needsSecret = provider !== "custom" && provider !== "stripe";
  const canContinue = Boolean(name.trim()) && (!needsSecret || Boolean(secret.trim())) &&
    !(provider === "stripe" && secret && !secret.startsWith("whsec_")) &&
    !(provider === "shopify" && (!shopifyAvailable || secret.length < 16));
  const sourceFull = full(sourceCapacity) && (provider !== "stripe" || Boolean(secret));
  const noCapacity = sourceFull || full(routeCapacity);
  const origin = created?.source.ingest_origin ||
    (created?.source.runtime === "go" || provider === "shopify" || (provider === "custom" && goCustom)
      ? undefined : legacyIngestOrigin);
  const testable = Boolean(created?.route && created.source.is_active && origin && destination?.is_active);
  const eventQuery = destination && created
    ? new URLSearchParams({ origin: "incoming", source_id: created.source.id, endpoint: destination.id, page_size: "5" }).toString()
    : "";

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!checked || restore || unknown || !destination?.is_active || !canContinue || noCapacity || created || pending.current) return;
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      // A failed network response can arrive after the server committed.
      // Keep this tab from resubmitting until the source can be inspected.
      try {
        sessionStorage.setItem(marker, "pending");
        wrote.current = true;
      } catch {
        setError("This browser could not save the request state. No connection was submitted.");
        return;
      }
      const response = await fetch("/api/control/projects/" + projectId + "/incoming/sources", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: AbortSignal.timeout(15_000),
        body: JSON.stringify({
          name: name.trim(),
          provider,
          routing: "rules",
          signing_secret: provider === "custom" ? "" : secret,
          reference_path: "",
          default_destination: destination.id,
        }),
      });
      if (knownCreationRejection(response.status)) {
        sessionStorage.removeItem(marker);
        wrote.current = false;
        setError("The connection was rejected. Check source credentials, destination availability, and project limits.");
        return;
      }
      const body: unknown = response.status === 201 ? await response.json() : null;
      const result = readWizardSource(body, provider, destination.id);
      if (!result) throw new Error("Unconfirmed");
      // Save the committed result before handling the nonessential local marker.
      setCreated({ ...result, sourceSecret: "" });
      setSourceSecret(result.sourceSecret);
      setSecret("");
      if (result.route) {
        try {
          sessionStorage.removeItem(marker);
          wrote.current = false;
        } catch { /* A stale marker prevents a duplicate. */ }
      }
      go(4);
    } catch {
      if (wrote.current) setUnknown(true);
      setSecret("");
      setError("Could not confirm whether creation finished. Check incoming settings before trying again.");
    } finally {
      setBusy(false);
      pending.current = false;
    }
  }

  async function checkDelivery() {
    if (!testable || !eventQuery || monitorRequest.current) return;
    const controller = new AbortController();
    monitorRequest.current = controller;
    setMonitoring(true);
    setMonitorError(false);
    try {
      const result = await readActivity(
        "/api/projects/" + projectId + "/events?" + eventQuery,
        parseEventPage, controller.signal,
      );
      if (controller.signal.aborted) return;
      if (!result) {
        setMonitorError(true);
        return;
      }
      setDelivery(result.results.find((event) => event.endpoint === destination?.id && event.origin === "incoming"));
    } finally {
      monitorRequest.current = null;
      if (!controller.signal.aborted) setMonitoring(false);
    }
  }

  return (
    <div className={styles.wizard}>
      <ol className={styles.steps} aria-label="Connection setup progress">
        {stepNames.map((label, i) => (
          <li key={label} aria-current={step === i + 1 ? "step" : undefined} data-complete={i + 1 < step}>
            <span aria-hidden="true">{i + 1}</span>{label}
          </li>
        ))}
      </ol>
      {restore ? (
        <section className="workspace-card">
          <p role="alert">This tab cannot safely confirm that the last source creation completed. Check incoming settings before creating another.</p>
          <Link className="workspace-button workspace-button-alt" href={incoming}>Check incoming sources</Link>
        </section>
      ) : (
        <section className={"workspace-card " + styles.panel}>
          <h2 ref={heading} tabIndex={-1}>{["Choose a sender", "Choose a destination", "Confirm routing", "Test and verify"][step - 1]}</h2>
          {step === 1 && (
            <form onSubmit={(event) => { event.preventDefault(); if (canContinue) go(2); }} className={styles.form}>
              <fieldset className={styles.providers}>
                <legend>Webhook sender</legend>
                {incomingProviders.map(({ id, label, detail }) => {
                  const unavailable = id === "shopify" && !shopifyAvailable;
                  return (
                    <label key={id} className={styles.option}>
                      <input type="radio" name="provider" checked={provider === id} disabled={unavailable}
                        onChange={() => { setProvider(id); setSecret(""); }} />
                      <span><strong>{label}</strong><small>{unavailable ? "Not available for this project." : detail}</small></span>
                    </label>
                  );
                })}
              </fieldset>
              <label className="workspace-field"><span>Source name</span>
                <input value={name} onChange={(event) => setName(event.target.value)} required maxLength={120} />
              </label>
              {provider !== "custom" ? (
                <label className="workspace-field"><span>{provider === "stripe" ? "Stripe endpoint signing secret (optional for setup)" : "Provider signing secret"}</span>
                  <input type="password" autoComplete="off" value={secret} onChange={(event) => setSecret(event.target.value)}
                    required={needsSecret} maxLength={255} pattern={provider === "stripe" ? "whsec_.+" : undefined} />
                  <small>{provider === "stripe"
                    ? "You can register the URL first. The source stays inactive until you save its whsec_ secret."
                    : "Use the provider credential documented for this source. Never put it in client code."}</small>
                </label>
              ) : <p className="workspace-muted">Hookstride generates the signing secret once when the source is created.</p>}
              <button type="submit" className="workspace-button" disabled={!canContinue}>Continue to destination</button>
            </form>
          )}
          {step === 2 && (
            <div className={styles.form}>
              <p>Choose an active HTTPS receiver in this project. Hookstride doesn’t send anything during setup.</p>
              <IncomingDestinationPicker projectId={projectId} initial={destinations} selected={destination} onSelect={setDestination}
                label="Destination" placeholder="Select an active destination" />
              {destinationWrite === "unconfirmed" && (
                <p role="alert">This tab cannot confirm whether the destination was created. <Link href={projectRoot + "/destinations"}>Review destinations</Link> before trying again. You can still select an existing destination.</p>
              )}
              {!showDestinationForm && destinationWrite !== "unconfirmed" && (
                <button type="button" className="workspace-button workspace-button-alt" disabled={!checked || destinationWrite !== "idle"} onClick={() => setShowDestinationForm(true)}>
                  Add a destination
                </button>
              )}
              {showDestinationForm && (
                <DestinationCreateForm projectId={projectId} reachabilityAvailable={props.reachabilityAvailable}
                  reachabilityRequired={props.reachabilityRequired} atomicContractAvailable={props.atomicContractAvailable}
                  transformationsAvailable={props.transformationsAvailable}
                  beginCreate={beginDestinationCreate} onCreateSettled={settleDestinationCreate}
                  interactionLocked={destinationWrite === "unconfirmed"}
                  onCancel={() => { if (!destinationPending.current) setShowDestinationForm(false); }}
                  onCreated={(newDestination, signingSecret) => {
                    if (newDestination.is_active) setDestination(newDestination);
                    setDestinationSecret(signingSecret);
                    setShowDestinationForm(false);
                  }} />
              )}
              <div className={styles.actions}>
                <button type="button" className="workspace-button workspace-button-alt" disabled={destinationWrite === "pending"}
                  onClick={() => { if (!destinationPending.current) { setShowDestinationForm(false); go(1); } }}>Back</button>
                <button type="button" className="workspace-button" disabled={!destination?.is_active || showDestinationForm || Boolean(destinationSecret)}
                  onClick={() => go(3)}>Continue to routing</button>
              </div>
            </div>
          )}
          {step === 3 && (
            <form onSubmit={create} className={styles.form}>
              <p>Every verified event from <strong>{name.trim()}</strong> will route to <strong>{destination?.name}</strong>. This saves the incoming source and its default route in one request.</p>
              <p>Need filters or reference routing instead? <Link href={incoming + "#incoming-source"}>Set that up in incoming settings</Link>. Nothing is submitted unless you select Create connection.</p>
              {noCapacity && <p role="alert">This project has no available {sourceFull ? "source" : "event route"} slots. Manage capacity in incoming settings before continuing.</p>}
              {error && <p role="alert">{error}</p>}
              <div className={styles.actions}>
                <button type="button" className="workspace-button workspace-button-alt" disabled={busy || unknown} onClick={() => go(2)}>Back</button>
                <button type="submit" className="workspace-button" disabled={!checked || busy || unknown || noCapacity}>
                  {busy ? "Creating…" : "Create connection"}
                </button>
                {unknown && <Link className="workspace-back" href={incoming}>Check incoming sources</Link>}
              </div>
            </form>
          )}
          {step === 4 && created && (
            <div className={styles.form}>
              {!created.route ? (
                <>
                  <p role="alert">The source exists, but the route could not be confirmed. Don’t create it again. Check or finish routing in incoming settings.</p>
                  <Link href={incoming + "#incoming-routing"}>Check routing</Link>
                </>
              ) : !origin ? (
                <p role="alert">Source and route are saved, but an HTTPS ingress address was not confirmed. Check incoming settings before sending anything.</p>
              ) : !created.source.is_active ? (
                <>
                  <p>Source and route are saved, but the source is inactive. Register this URL with your provider, then add the endpoint signing secret in incoming settings.</p>
                  <label className="workspace-field"><span>Incoming HTTPS URL</span>
                    <input readOnly value={origin + (origin.endsWith("/go") ? "/ingest/v1/" : "/ingest/v2/") + created.source.id + "/"} />
                  </label>
                  <Link href={incoming + "#incoming-source"}>Save the provider secret</Link>
                </>
              ) : (
                <>
                  <p>The source and default route are saved. Send a signed test from your provider or your own test sender. This wizard does not send an event for you.</p>
                  <IncomingTestGuide projectId={projectId} source={created.source} destination={destination}
                    routes={[created.route]} bindings={[]} ingestOrigin={origin} />
                  <div className={styles.actions}>
                    <button type="button" className="workspace-button" disabled={!testable || monitoring}
                      onClick={() => void checkDelivery()}>{monitoring ? "Checking…" : "Check delivery status"}</button>
                    <Link className="workspace-back" href={projectRoot + "/events?" + eventQuery}>Open filtered delivery logs</Link>
                  </div>
                  <p aria-live="polite">
                    {monitorError ? "Delivery status could not be checked. Retry or open the delivery logs."
                      : delivery?.status === "delivered" ? "Delivered. The receiver accepted the webhook."
                      : delivery?.status === "failed" ? "Delivery failed. Open the logs to check the attempts and receiver response."
                      : delivery ? "Accepted for delivery, but not delivered yet. Check the logs for attempts and retries."
                      : "No matching delivery has been confirmed yet. Check the source URL, signing secret, and provider test, then check again."}
                  </p>
                </>
              )}
              <Link className="workspace-back" href={projectRoot + "/connections"}>Back to connections</Link>
            </div>
          )}
        </section>
      )}
      {destinationSecret && <OneTimeSecretModal secret={destinationSecret} title="Save the destination signing secret"
        description="Store this one-time secret in your receiving backend." copyLabel="Copy destination secret"
        onDone={() => setDestinationSecret("")} />}
      {sourceSecret && <OneTimeSecretModal secret={sourceSecret} title="Save the source signing secret"
        description="Store this one-time secret in the webhook sender. It is separate from the destination secret."
        copyLabel="Copy source secret" onDone={() => setSourceSecret("")} />}
    </div>
  );
}
