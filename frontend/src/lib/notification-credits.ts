export type NotificationCreditSnapshot = {
  balance: number;
  offer: { quantity: number; amount_minor: number; currency: "GHS" } | null;
  paid_admission_available: boolean;
  project_hour_limit: number | null;
  workspace_hour_limit: number | null;
};

const count = (v: unknown): v is number => typeof v === "number" && Number.isSafeInteger(v) && v >= 0;
const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
export function parseNotificationCredits(v: unknown): NotificationCreditSnapshot | null {
  if (!object(v) || !count(v.balance) || typeof v.paid_admission_available !== "boolean") return null;
  const project = v.project_hour_limit, workspace = v.workspace_hour_limit;
  if (v.paid_admission_available ? (!count(project) || !count(workspace) || project === 0 || workspace < project || workspace > 10000) : (project !== null || workspace !== null)) return null;
  const offer = v.offer;
  if (offer !== null && (!v.paid_admission_available || !object(offer) || !count(offer.quantity) || offer.quantity === 0 || offer.quantity > 1000000 ||
    !count(offer.amount_minor) || offer.amount_minor < 100 || offer.amount_minor > 1000000000 || offer.currency !== "GHS")) return null;
  return { balance: v.balance, paid_admission_available: v.paid_admission_available,
    project_hour_limit: project as number | null, workspace_hour_limit: workspace as number | null,
    offer: offer === null ? null : { quantity: offer.quantity as number, amount_minor: offer.amount_minor as number, currency: "GHS" } };
}
