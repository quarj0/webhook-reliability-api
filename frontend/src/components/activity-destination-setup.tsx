"use client";

import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { DestinationSetupContract } from "@/components/destination-setup-contract";
import { DestinationTestStep } from "@/components/destination-test-step";
import { DestinationCreateForm } from "@/components/destination-create-form";
import type { Destination } from "@/lib/types";
import { OneTimeSecretModal } from "@/components/one-time-secret-modal";

export function ActivityDestinationSetup({
  projectId,
  reachabilityAvailable,
  reachabilityRequired,
  atomicContractAvailable = false,
  transformationsAvailable,
}: {
  projectId: string;
  reachabilityAvailable?: boolean;
  reachabilityRequired?: boolean;
  atomicContractAvailable?: boolean;
  transformationsAvailable?: boolean;
}) {
  const [creating, setCreating] = useState(false);
  const [secret, setSecret] = useState("");
  const [created, setCreated] = useState<Destination | null>(null);
  const [contractReady, setContractReady] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const router = useRouter();

  function close() {
    setCreating(false);
    trigger.current?.focus();
  }

  return (
    <div className="activity-destination-setup">
      <button
        ref={trigger}
        type="button"
        className="workspace-button"
        aria-expanded={creating}
        onClick={() => setCreating((open) => !open)}
        disabled={creating || Boolean(secret || created)}
      >
        Add destination
      </button>
      {creating && (
        <DestinationCreateForm
          projectId={projectId}
          reachabilityAvailable={reachabilityAvailable}
          reachabilityRequired={reachabilityRequired}
          atomicContractAvailable={atomicContractAvailable}
          transformationsAvailable={transformationsAvailable}
          onCancel={close}
          onCreated={(destination, signingSecret, contractReady) => {
            close();
            setCreated(destination);
            setContractReady(contractReady === true);
            setSecret(signingSecret);
          }}
        />
      )}
      {created && !secret && !contractReady && (
        <DestinationSetupContract key={created.id} projectId={projectId} destination={created}
          transformationsAvailable={transformationsAvailable}
          onContinue={() => setContractReady(true)}
          onFinishLater={() => { setCreated(null); router.refresh(); }} />
      )}
      {created && !secret && contractReady && (
        <DestinationTestStep
          projectId={projectId}
          destination={created}
          onDone={() => {
            setCreated(null);
            setContractReady(false);
            router.refresh();
            requestAnimationFrame(() => trigger.current?.focus());
          }}
        />
      )}
      {secret && (
        <OneTimeSecretModal
          secret={secret}
          title="Save your signing secret"
          description="This secret is shown only once. Store it in your receiving backend."
          copyLabel="Copy secret"
          onDone={() => {
            setSecret("");
          }}
        />
      )}
    </div>
  );
}
