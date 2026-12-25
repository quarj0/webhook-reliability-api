// Classify public handoff prompts and validate only the scoped server receipt.
export type HandoffTopic = "other" | "integration" | "account";
export type HandoffContext = {
  projectName?: string;
  eventId?: string;
  destinationId?: string;
  utcWindow?: readonly [string, string];
  httpStatus?: string;
};

const human = /^(?:(?:please[, ]+)?(?:(?:can|could|may|would) (?:i|we|you) (?:please )?|(?:i (?:want|need|would like) to |please (?:let me |help me )?))?(?:(?:speak|talk|chat|connect)(?: me)? (?:with|to) (?:a |an )?(?:real )?(?:human|person|engineer|support agent)|open (?:a )?support ticket)|(?:please )?(?:i )?(?:need|want|request) human support)(?:[.?!,:;]|$)/i;
const account = /\b(?:mfa|2fa|totp|authenticator|recovery codes?|account access|sign[- ]?in|log[- ]?in)\b/i;
const recovery = /\b(?:lost|locked out|recover(?:y)?|can't|cannot|can’t|unable|no longer (?:have|can)|new (?:phone|device))\b/i;
const delivery = /\b(?:webhooks?|deliver(?:y|ies)|destinations?|intake|backend|retry|retries|dlq|events?)\b/i;
const unresolved = /\b(?:still|keeps?|ongoing|unresolved|persistent|repeated(?:ly)?|failing again|after (?:retrying|a retry|troubleshooting)|outage)\b/i;
const problem = /\b(?:fail(?:s|ed|ing|ures?)?|errors?|outage|down|tim(?:e|ed) out|timeouts?|not (?:working|delivered|receiving)|stuck|missing|[45][0-9]{2})\b/i;

export function explicitHumanRequest(message: string): boolean {
  const firstLine = message.trim().split(/\r?\n/, 1)[0] ?? "";
  if (/\b(?:don't|don’t|do not|without|not looking to|no need to)\b/i.test(firstLine)) return false;
  return /^(?:human|human support|support agent|real person)[?!.]*$/i.test(firstLine) || human.test(firstLine);
}

export function handoffTopic(message: string, needsHuman = false): HandoffTopic | null {
  if (account.test(message) && recovery.test(message)) return "account";
  if (delivery.test(message) && problem.test(message) && (unresolved.test(message) || needsHuman)) return "integration";
  return explicitHumanRequest(message) ? "other" : null;
}

export function handoffHref(topic: HandoffTopic): string {
  return "/support?topic=" + (topic === "integration" ? "api" : topic) + "#send-message";
}

const projectLabel = /^project(?: name)?\s*:\s*(.{1,60})$/i;
const credential = /(?:\b(?:password|credential|authorization|signature|secret|otp|token|bearer|key|cookie|payload|header|recovery code)\b|\b(?:whr(?:ctl|k)|whsec|whpc|sk|pk|gh[pousr]|AKIA)[_.-]|\b[a-z0-9]{20,}\b|\b[0-9]{6,}\b)/i;
const eventLabel = /^event(?: id)?\s*:\s*([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}|evt_(?:test_)?[a-z0-9]{4,48})$/i;
const destinationLabel = /^destination(?: uuid| id)?\s*:\s*([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})$/i;
const statusLabel = /^(?:http(?: status)?|status code)\s*:\s*([1-5][0-9]{2})$/i;
const utcLabel = /^utc window\s*:\s*(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)\s*(?:to|–|—|\/)\s*(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)$/i;

function validUtc(value: string): boolean {
  const ms = Date.parse(value);
  return Number.isFinite(ms) && new Date(ms).toISOString().replace(".000Z", "Z") === value;
}

export function extractHandoffContext(message: string, topic: HandoffTopic): HandoffContext {
  if (topic === "account") return {}; // Never prefill account proof or recovery details.
  const result: HandoffContext = {};
  for (const input of message.split(/\r?\n/, 24)) {
    const line = input.trim();
    const project = projectLabel.exec(line)?.[1];
    if (!result.projectName && project && /^[a-z0-9][a-z0-9 _-]*$/i.test(project) && !credential.test(project.replace(/[_-]/g, " ")) && !credential.test(project)) {
      result.projectName = project;
    }
    result.eventId ??= eventLabel.exec(line)?.[1];
    result.destinationId ??= destinationLabel.exec(line)?.[1]?.toLowerCase();
    result.httpStatus ??= statusLabel.exec(line)?.[1];
    const utc = utcLabel.exec(line);
    if (!result.utcWindow && utc) {
      const start = utc[1].toUpperCase();
      const end = utc[2].toUpperCase();
      if (validUtc(start) && validUtc(end) && start < end) result.utcWindow = [start, end];
    }
  }
  return result;
}

export function formatHandoffContext(context: HandoffContext): string {
  return [
    context.projectName && "Project: " + context.projectName,
    context.eventId && "Event ID: " + context.eventId,
    context.destinationId && "Destination UUID: " + context.destinationId,
    context.utcWindow && "UTC window: " + context.utcWindow.join(" to "),
    context.httpStatus && "HTTP status: " + context.httpStatus,
  ].filter(Boolean).join("\n");
}

let staged: { topic: HandoffTopic; draft: string; expires: number } | null = null;

export const SUPPORT_HANDOFF_DRAFT_EVENT = "hookstride:support-handoff-draft";

export function stageSupportHandoff(topic: HandoffTopic, context: HandoffContext) {
  const draft = formatHandoffContext(context);
  staged = draft ? { topic, draft, expires: Date.now() + 30_000 } : null;
  const entry = staged;
  if (!entry) return;
  window.setTimeout(() => {
    if (staged === entry) staged = null;
  }, 30_000);
  window.dispatchEvent(new Event(SUPPORT_HANDOFF_DRAFT_EVENT));
}

export function consumeSupportHandoff(topic: string | undefined): string {
  const entry = staged;
  if (!entry || entry.topic !== topic) return "";
  staged = null;
  return entry.expires > Date.now() ? entry.draft : "";
}


export const HUMAN_HANDOFF_MESSAGE = "Talk to a person";

export type QueuedHandoff = {
  status: "open" | "in_progress" | "resolved" | "closed";
  assigned: boolean;
  ticket_id: string;
  reference: string;
};
export const handoffTicketId = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
export function parseQueuedHandoff(value: unknown): QueuedHandoff | null {
  if (!value || typeof value !== "object") return null;
  const item = value as Record<string, unknown>;
  return item.kind === "human_handoff" && (item.status === "open" || item.status === "in_progress" || item.status === "resolved" || item.status === "closed") &&
    typeof item.assigned === "boolean" && typeof item.ticket_id === "string" && handoffTicketId.test(item.ticket_id) &&
    typeof item.reference === "string" && /^HS-[0-9A-F]{12}$/.test(item.reference)
    ? { status: item.status, assigned: item.assigned, ticket_id: item.ticket_id, reference: item.reference }
    : null;
}
