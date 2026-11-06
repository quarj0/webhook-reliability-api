"use client";

import { FormEvent, useState } from "react";
import toast from "react-hot-toast";

type Provider = "custom" | "paystack" | "github" | "stripe";
type Routing = "rules" | "reference";
type Input = {
  name: string; provider: Provider; routing: Routing;
  reference_path: string; signing_secret?: string;
};

export function SupportCreateConnection({
  base, onCreated,
}: { base: string; onCreated: () => Promise<void> }) {
  const [name, setName] = useState("");
  const [provider, setProvider] = useState<Provider>("custom");
  const [routing, setRouting] = useState<Routing>("rules");
  const [referencePath, setReferencePath] = useState("");
  const [credential, setCredential] = useState("");
  const [pending, setPending] = useState<Input | null>(null);
  const [issuedSecret, setIssuedSecret] = useState("");
  const [busy, setBusy] = useState(false);

  function review(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!name.trim()) return;
    setPending({
      name: name.trim(), provider, routing, reference_path: referencePath.trim(),
      ...(provider !== "custom" ? { signing_secret: credential } : {}),
    });
  }

  async function confirm() {
    if (!pending || busy) return;
    setBusy(true);
    try {
      const response = await fetch(base, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(pending),
      });
      const data = await response.json() as { signing_secret?: string; detail?: string };
      if (!response.ok) throw new Error(data.detail || "Could not create connection.");
      // This value is shown only in this protected form; never in chat/AI history.
      setIssuedSecret(data.signing_secret ?? "");
      setCredential("");
      setName("");
      setReferencePath("");
      setPending(null);
      await onCreated();
      toast.success("Incoming connection created.");
    } catch (error) {
      toast.error((error as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="hs-support-action-form">
      {issuedSecret && (
        <div className="hs-support-action-note" role="status">
          <strong>Save the one-time signing secret securely.</strong>
          <code className="hs-support-secret">{issuedSecret}</code>
          <p>It is not sent to the AI assistant or saved in chat history.</p>
          <button type="button" onClick={() => setIssuedSecret("")}>I've saved it</button>
        </div>
      )}
      <form onSubmit={review}>
        <h4>Create incoming connection</h4>
        <label>Name<input value={name} maxLength={120} required
          onChange={(event) => setName(event.target.value)} /></label>
        <label>Provider<select value={provider}
          onChange={(event) => {
            setProvider(event.target.value as Provider);
            setCredential("");
            setPending(null);
          }}>
          <option value="custom">Custom</option>
          <option value="paystack">Paystack</option>
          <option value="github">GitHub</option>
          <option value="stripe">Stripe</option>
        </select></label>
        <label>Routing<select value={routing}
          onChange={(event) => setRouting(event.target.value as Routing)}>
          <option value="rules">Event rules</option>
          <option value="reference">Reference bindings</option>
        </select></label>
        <label>Reference JSON field (optional)<input maxLength={160}
          value={referencePath}
          onChange={(event) => setReferencePath(event.target.value)} /></label>
        {provider !== "custom" && (
          <label>Provider signing secret {provider === "stripe" ? "(optional initially)" : ""}
            <input type="password" autoComplete="off" value={credential}
              maxLength={255} required={provider !== "stripe"}
              onChange={(event) => setCredential(event.target.value)} />
          </label>
        )}
        <button type="submit" disabled={busy}>Review connection</button>
      </form>
      {pending && (
        <div className="hs-support-action-review" role="group"
          aria-label="Confirm connection creation">
          <strong>Confirm creation</strong>
          <p>{pending.name} · {pending.provider} · {pending.routing}
            {pending.signing_secret ? " · Secret provided privately" : ""}</p>
          <div className="hs-support-inline-actions">
            <button type="button" disabled={busy} onClick={() => void confirm()}>
              {busy ? "Creating…" : "Confirm create"}
            </button>
            <button type="button" disabled={busy} onClick={() => setPending(null)}>Cancel</button>
          </div>
        </div>
      )}
    </div>
  );
}
