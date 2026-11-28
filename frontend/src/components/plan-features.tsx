export function PlanFeatures() {
  return (
    <div
      className="plan-features"
      aria-label="Plan allowances and access"
    >
      <h3>Choose the allowance and access your workspace needs.</h3>
      <p>
        Free is for one active project without team invitations. Team and Flex
        support additional projects and invitations. Delivery history retention
        varies by plan; replay requires an available event and sufficient
        allowance.
      </p>
      <p>
        Workspace roles and plan entitlements determine access. The incoming
        gateway counts each distinct accepted provider notification once;
        outbound fan-out counts each destination separately. Automatic retries
        and idempotent duplicates do not consume additional units.
      </p>
    </div>
  );
}
