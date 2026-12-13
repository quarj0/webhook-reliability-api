"use client";

import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { DestinationTestStep } from "@/components/destination-test-step";
import { DestinationCreateForm } from "@/components/destination-create-form";
import type { Destination } from "@/lib/types";
import { OneTimeSecretModal } from "@/components/one-time-secret-modal";

export function ActivityDestinationSetup({
  projectId,
  reachabilityRequired,
  reachabilityAvailable,
}: {
  projectId: string;
  reachabilityRequired?: boolean;
  reachabilityAvailable?: boolean;
}) {
  const [creating, setCreating] = useState(false);
  const [secret, setSecret] = useState("");
  const [created, setCreated] = useState<Destination | null>(null);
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
        disabled={creating || Boolean(secret)}
      >
        Add destination
      </button>
      {creating && (
        <DestinationCreateForm
          projectId={projectId}
          reachabilityRequired={reachabilityRequired}
          reachabilityAvailable={reachabilityAvailable}
          onCancel={close}
          onCreated={(destination, signingSecret) => {
            close();
            setCreated(destination);
            setSecret(signingSecret);
            if (!signingSecret) router.refresh();
          }}
        />
      )}
      {created && !secret && (
        <DestinationTestStep
          projectId={projectId}
          destination={created}
          onDone={() => {
            setCreated(null);
            trigger.current?.focus();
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
            router.refresh();
          }}
        />
      )}
    </div>
  );
}
