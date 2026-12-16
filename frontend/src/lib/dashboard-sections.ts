// The route suffix and label belong to the dashboard, not to the mode's data.
export const unscopedDashboardSections = {
  overview: "Delivery Overview & Telemetry",
  events: "Delivery Inspector",
  issues: "Dead Letter Queue & Auto-Replay Recovery",
  "test-studio": "Interactive Test Webhook Studio",
  sources: "Inbound Webhook Sources",
  destinations: "Outbound Destinations & Auto-Replay Policies",
  connections: "Conditional Routing & Payload Transforms",
  "customer-portal": "Customer-Facing Webhook Portal",
  alerts: "Failure Alerts & Notification Channels",
  settings: "Project Settings",
  security: "API Keys & Security",
  billing: "Billing, Prepaid Credits & Plan Quota",
  analytics: "Delivery Analytics",
} as const;

export function emptyDashboardSection(value: unknown): keyof typeof unscopedDashboardSections | null {
  return typeof value === "string" && Object.hasOwn(unscopedDashboardSections, value)
    ? value as keyof typeof unscopedDashboardSections
    : null;
}
