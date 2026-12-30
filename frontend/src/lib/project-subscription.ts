const statuses = {
  active: "Active", trialing: "Trialing", past_due: "Past due",
  cancelled: "Cancelled", inactive: "Inactive",
};

export function subscriptionSummary(value: unknown) {
  if (!value || typeof value !== "object") return null;
  const { plan_code, status, current_period_end } = value as Record<string, unknown>;
  if (typeof plan_code !== "string" || !/^[a-z0-9_.-]{1,80}$/i.test(plan_code) ||
      typeof status !== "string" || !Object.hasOwn(statuses, status)) return null;
  if (current_period_end !== null && (typeof current_period_end !== "string" ||
      current_period_end.length > 64 || !Number.isFinite(Date.parse(current_period_end)))) return null;
  return {
    plan: plan_code,
    status: statuses[status as keyof typeof statuses],
    periodEnd: current_period_end === null ? null : new Date(current_period_end).toISOString(),
  };
}
