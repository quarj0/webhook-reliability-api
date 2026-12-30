// Billing returns are never authority. Only accept the provider's bounded opaque
// reference and a canonical project; the authenticated API rechecks ownership.
const projectId = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const reference = /^[A-Za-z0-9_.-]{12,100}$/;

export function billingProject(value: string | null | undefined) {
  return typeof value === "string" && projectId.test(value) ? value.toLowerCase() : null;
}

export function checkoutReference(value: string | null | undefined) {
  return typeof value === "string" && reference.test(value) ? value : null;
}

export function billingReturnDestination(project: string, receipt?: string | null) {
  const canonical = billingProject(project);
  if (!canonical) return null;
  const query = new URLSearchParams({ mode: "production", section: "billing", billing_project: canonical });
  const payment = checkoutReference(receipt);
  if (payment) query.set("reference", payment);
  return "/dashboard?" + query;
}

export function readBillingReturn(params: URLSearchParams) {
  if (params.get("mode") !== "production" || params.get("section") !== "billing" ||
      params.getAll("mode").length !== 1 || params.getAll("section").length !== 1 ||
      params.getAll("billing_project").length !== 1 || params.getAll("reference").length > 1) return null;
  const project = billingProject(params.get("billing_project"));
  if (!project) return null;
  const receipt = checkoutReference(params.get("reference"));
  if (params.has("reference") && !receipt) return null;
  return { project, reference: receipt };
}

export function billingSignInDestination(input: string | null | undefined) {
  if (!input?.startsWith("/dashboard?") || input.length > 280) return null;
  const params = new URLSearchParams(input.slice("/dashboard?".length));
  if ([...params.keys()].some(key => !["mode", "section", "billing_project", "reference"].includes(key))) return null;
  const billing = readBillingReturn(params);
  return billing ? billingReturnDestination(billing.project, billing.reference) : null;
}
