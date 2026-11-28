export function PlanFeatures() {
  return (
    <div
      className="plan-features"
      aria-label="Features included with every plan"
    >
      <h3>Same core features on Free, Team and Flex.</h3>
      <p>
        Every plan includes signed delivery, automatic retries, idempotent
        ingestion, manual replay, searchable delivery logs, delivery health, and
        access to the API, CLI and dashboard. Choose a plan for its event
        allowance and payment model.
      </p>
      <p>
        Workspace roles control who can manage destinations, keys, teammates and
        billing. A paid plan does not change those permissions. The incoming
        gateway supports verified provider webhooks and routing to project
        destinations.
      </p>
    </div>
  );
}
