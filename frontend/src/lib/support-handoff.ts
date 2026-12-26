// Classify public handoff prompts and validate only the scoped server receipt.
export type HandoffTopic = "other" | "integration" | "account" | "billing";
export type HandoffContext = {
  projectName?: string;
  eventId?: string;
  destinationId?: string;
  utcWindow?: readonly [string, string];
  httpStatus?: string;
};

const human = /^(?:(?:please[, ]+)?(?:(?:can|could|may|would) (?:i|we|you) (?:please )?|(?:i (?:want|need|would like) to |please (?:let me |help me )?))?(?:(?:speak|talk|chat|connect)(?: me)? (?:with|to) (?:a |an )?(?:real )?(?:human|person|engineer|support agent)|(?:open|create|file|submit) (?:a |the )?(?:support ticket|support request)(?: now)?)|(?:please )?(?:i )?(?:need|want|request) human support)(?: about (?:billing|pricing|payment|my account|account access|delivery|webhooks?|an issue|this issue))?(?:,? please)?[?!.]*$/i;
const declined = /\b(?:don['’]t|do not|doesn['’]t|does not|didn['’]t|without|not looking to|not want|no need to|only asking|just asking|no ticket)\b/i;
const handoffLanguage = /\b(?:human(?: support| agent)?|support agent|real person|someone to ask|talk to a person|talk to someone|speak to a person|ticket|support request)\b/i;
const describesHandoff = /\b(?:how (?:do|can|should) (?:i|we)|what does|what is the meaning|what happens if|what if|example|quote|explain|how to)\b/i;

export function declinesOrDescribesHandoff(message: string): boolean {
  return handoffLanguage.test(message) && (declined.test(message) || describesHandoff.test(message) || /[‘“\"][^’”\"]+[’”\"]/.test(message));
}
const detailLine = /^(?:project(?: name)?|event(?: id)?|destination(?: uuid| id)?|utc window|http(?: status)?|status code|authorization|otp|password|signing secret|api key|payload)\s*:/i;
const account = /\b(?:mfa|2fa|totp|authenticator|recovery codes?|account access|sign[- ]?in|log[- ]?in)\b/i;
const recovery = /\b(?:lost|locked out|recover(?:y)?|can't|cannot|can’t|unable|no longer (?:have|can)|new (?:phone|device))\b/i;
const delivery = /\b(?:webhooks?|deliver(?:y|ies)|destinations?|intake|backend|retry|retries|dlq|events?)\b/i;
const unresolved = /\b(?:still|keeps?|ongoing|unresolved|persistent|repeated(?:ly)?|failing again|after (?:retrying|a retry|troubleshooting)|outage)\b/i;
const problem = /\b(?:fail(?:s|ed|ing|ures?)?|errors?|outage|down|tim(?:e|ed) out|timeouts?|not (?:working|delivered|receiving)|stuck|missing|[45][0-9]{2})\b/i;

export function explicitHumanRequest(message: string): boolean {
  if (declinesOrDescribesHandoff(message)) return false;
  const lines = message.trim().split(/\r?\n/);
  if (lines.slice(1).some(line => line.trim() && !detailLine.test(line.trim()))) return false;
  // An exact request may carry a known metadata field. Never interpret
  // arbitrary trailing prose, quotes, instructions or diagnostic values.
  const firstLine = (lines[0] ?? "").trim();
  const metadata = firstLine.search(/[.?!]\s+(?=(?:authorization|otp|password|signing secret|api key|payload)\s*:)/i);
  const request = metadata < 0 ? firstLine : firstLine.slice(0, metadata);
  return /^(?:human|human support|support agent|real person)[?!.]*$/i.test(request) ||
    /^(?:i )?(?:need|want|would like) (?:someone|a person) (?:to ask|to speak to|to talk to)(?: about (?:this|billing|pricing|payment|my account|account access|delivery|webhooks?|an issue|this issue))?(?:,? please)?[?!.]*$/i.test(request) ||
    human.test(request);
}

// A generic follow-up never authorizes a new ticket by itself. The widget
// calls this only while a concrete same-scope offer exists.
export function confirmsHumanHandoff(message: string): boolean {
  return /^(?:please )?(?:submit|send|file|open|create) (?:the |this )?(?:support )?(?:request|ticket)(?: now| please)?[?!.]*$/i.test(message.trim());
}

export function handoffTopic(message: string, needsHuman = false): HandoffTopic | null {
  if (declinesOrDescribesHandoff(message)) return null;
  if (account.test(message) && recovery.test(message)) return "account";
  if (delivery.test(message) && problem.test(message) && (unresolved.test(message) || needsHuman)) return "integration";
  if (needsHuman && /\b(?:refund|chargeback|payment dispute|disputed charge)\b/i.test(message)) return "billing";
  if (explicitHumanRequest(message)) {
    if (/\b(?:billing|pricing|payment)\b/i.test(message)) return "billing";
    if (/\b(?:my account|account access)\b/i.test(message)) return "account";
    if (/\b(?:delivery|webhooks?)\b/i.test(message)) return "integration";
    return "other";
  }
  return null;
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
  if (topic === "account" || topic === "billing") return {}; // Never prefill account proof or recovery details.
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


type PublicHandoffAttempt = {
  id: string; conversation?: string; projectId?: string;
  topic?: HandoffTopic; eventId?: string;
};
const publicHandoffKey = (scope: string) => "hookstride:support:pending-public-handoff:v2:" + scope;

export function readPublicHandoff(scope: string, projectId?: string): PublicHandoffAttempt | null {
  try {
    const item = JSON.parse(sessionStorage.getItem(publicHandoffKey(scope)) ?? "null");
    if (!item || typeof item.id !== "string" || !handoffTicketId.test(item.id) ||
        item.projectId !== projectId ||
        (item.conversation !== undefined && (typeof item.conversation !== "string" ||
          !item.conversation || item.conversation.length > 500))) return null;
    if (item.topic !== undefined && !["billing", "account", "integration", "other"].includes(item.topic)) return null;
    if (item.eventId !== undefined && (!projectId || typeof item.eventId !== "string" || !handoffTicketId.test(item.eventId))) return null;
    return { id: item.id, conversation: item.conversation, projectId, topic: item.topic, eventId: item.eventId };
  } catch { return null; }
}

export function rememberPublicHandoff(scope: string, value: PublicHandoffAttempt) {
  try {
    sessionStorage.setItem(publicHandoffKey(scope), JSON.stringify(value));
    const saved = readPublicHandoff(scope, value.projectId);
    return saved?.id === value.id && saved.conversation === value.conversation &&
      saved.topic === value.topic && saved.eventId === value.eventId;
  } catch { return false; }
}

export function clearPublicHandoff(scope: string, projectId: string | undefined, id: string) {
  try {
    if (readPublicHandoff(scope, projectId)?.id === id) sessionStorage.removeItem(publicHandoffKey(scope));
  } catch { /* An unconfirmed request stays bound to its original identity. */ }
}
