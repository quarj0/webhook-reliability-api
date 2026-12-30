"use client";

import { FormEvent, useState } from "react";
import Link from "next/link";
import toast from "react-hot-toast";
import { Check } from "lucide-react";
import { OneTimeSecretModal } from "@/components/one-time-secret-modal";

type Created = { name: string; url: string; id: string };

export function SupportDestinationSetup({
  projectId,
  onBack,
  onCredentialGuardChange,
}: {
  projectId: string;
  onBack: () => void;
  onCredentialGuardChange?: (locked: boolean) => void;
}) {
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [reviewing, setReviewing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [created, setCreated] = useState<Created | null>(null);
  const [secret, setSecret] = useState("");

  function review(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const proposedName = name.trim();
    const proposedUrl = url.trim();
    try {
      const receiver = new URL(proposedUrl);
      if (
        receiver.protocol !== "https:" ||
        receiver.username ||
        receiver.password ||
        !receiver.hostname ||
        receiver.hash ||
        proposedUrl.length > 500 ||
        proposedName.length < 1 ||
        proposedName.length > 120
      ) {
        throw new Error();
      }
      setName(proposedName);
      setUrl(proposedUrl);
      setReviewing(true);
    } catch {
      toast.error("Provide a name and valid HTTPS receiver URL.");
    }
  }

  async function createDestination() {
    if (!reviewing || busy || created) return;
    onCredentialGuardChange?.(true);
    setBusy(true);
    let retainGuardForSecret = false;
    try {
      // This is the ordinary authenticated destination API. The server checks
      // membership, minimum role and SSRF-safe receiver URL validation.
      // The AI has no authority to call this endpoint.
      const response = await fetch(
        "/api/projects/" + projectId + "/destinations",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name, url }),
        },
      );
      const data = (await response.json().catch(() => ({}))) as {
        destination?: Created;
        signing_secret?: string;
      };
      if (!response.ok || !data.destination) {
        toast.error(
          response.status === 403
            ? "Your project role cannot create destinations."
            : "Could not create destination. Check its URL and try again.",
        );
        return;
      }
      setCreated(data.destination);
      const nextSecret =
        typeof data.signing_secret === "string" ? data.signing_secret : "";
      retainGuardForSecret = Boolean(nextSecret);
      setSecret(nextSecret);
      toast.success("Destination created.");
    } catch {
      toast.error("Destination service unavailable.");
    } finally {
      setBusy(false);
      if (!retainGuardForSecret) onCredentialGuardChange?.(false);
    }
  }

  const managementUrl = "/dashboard/projects/" + projectId + "/destinations";

  return (
    <>
      {secret && (
        <OneTimeSecretModal
          secret={secret}
          title="Save your signing secret"
          description="This secret is shown only once. Store it securely; never paste it into support chat."
          copyLabel="Copy secret"
          onDone={() => {
            setSecret("");
            onCredentialGuardChange?.(false);
          }}
        />
      )}
      <div className="hs-support-destination" aria-label="Destination setup">
        <button type="button" className="hs-support-back" onClick={onBack}>
          ← Back to conversation
        </button>
        {created ? (
          <div className="hs-support-destination-done">
            <Check size={22} aria-hidden="true" />
            <h3>Destination created</h3>
            <p>
              <strong>{created.name}</strong> was created. Configure its delivery settings and test the receiver before sending application events.
            </p>
            {!secret && <Link href={managementUrl + "/" + created.id + "/delivery"}>Configure delivery settings →</Link>}
            <Link href={managementUrl}>Open Destinations →</Link>
          </div>
        ) : reviewing ? (
          <div className="hs-support-destination-review">
            <h3>Confirm destination</h3>
            <p>This will create a destination in your selected project.</p>
            <dl>
              <dt>Name</dt>
              <dd>{name}</dd>
              <dt>Receiver URL</dt>
              <dd>{url}</dd>
            </dl>
            <p>
              Only approve URLs you control. Hookstride may send webhook events
              to this receiver after you configure routing.
            </p>
            <div className="hs-support-destination-buttons">
              <button
                type="button"
                disabled={busy}
                onClick={() => setReviewing(false)}
              >
                Edit
              </button>
              <button
                type="button"
                disabled={busy}
                className="hs-support-primary"
                onClick={createDestination}
              >
                {busy ? "Creating…" : "Confirm & create"}
              </button>
            </div>
          </div>
        ) : (
          <form onSubmit={review} className="hs-support-destination-form">
            <h3>Add a destination</h3>
            <p>
              Enter a trusted HTTPS endpoint in your application. No changes
              will be made until you review and confirm.
            </p>
            <label>
              Name
              <input
                required
                minLength={1}
                maxLength={120}
                autoComplete="off"
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="My webhook receiver"
              />
            </label>
            <label>
              HTTPS receiver URL
              <input
                required
                type="url"
                maxLength={500}
                autoComplete="off"
                value={url}
                onChange={(event) => setUrl(event.target.value)}
                placeholder="https://example.com/webhooks"
              />
            </label>
            <button type="submit" className="hs-support-primary">
              Review destination
            </button>
          </form>
        )}
      </div>
    </>
  );
}
