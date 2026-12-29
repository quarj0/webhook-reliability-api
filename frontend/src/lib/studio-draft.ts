import { validStudioDraft } from "./dashboard-test-studio";

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
export const validDraftId = (value: unknown): value is string =>
  typeof value === "string" && uuid.test(value);

export type DraftScope = { actor: string; workspace: string; project: string; environment: "production" };
export type StudioConfiguration = { destination: string; event_type: string; payload_json: string };
export type StudioDraftReceipt = DraftScope & { revision: string | null; draft?: StudioConfiguration | null };

export function studioDraftScope(identity: string, project: string): DraftScope | null {
  try {
    // useLiveResources includes the verified project suffix in durableIdentity.
    const suffix = ":" + project;
    if (!identity.endsWith(suffix)) return null;
    const value: unknown = JSON.parse(identity.slice(0, -suffix.length));
    if (!Array.isArray(value) || value.length !== 4 || !validDraftId(project) ||
        !validDraftId(value[0]) || !validDraftId(value[1]) || value[2] !== "Production" ||
        !["owner", "admin", "developer"].includes(value[3])) return null;
    return {actor: value[0], workspace: value[1], project, environment: "production"};
  } catch { return null; }
}

export function studioScopeHeaders(scope: DraftScope): Record<string, string> {
  return {
    "X-Hookstride-Studio-Actor": scope.actor,
    "X-Hookstride-Studio-Workspace": scope.workspace,
    "X-Hookstride-Project-Environment": "v1:production",
  };
}

export function validStudioConfiguration(value: unknown): value is StudioConfiguration {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const row = value as Record<string, unknown>;
  return Object.keys(row).length === 3 && validDraftId(row.destination)
    && validStudioDraft(row.event_type, row.payload_json);
}

export function matchedStudioDraft(value: unknown, scope: DraftScope, receiptOnly: boolean): StudioDraftReceipt | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const row = value as Record<string, unknown>;
  if (row.project !== scope.project || row.actor !== scope.actor || row.workspace !== scope.workspace
      || row.environment !== scope.environment) return null;
  if (receiptOnly) {
    if (!validDraftId(row.revision) || "draft" in row || Object.keys(row).length !== 5) return null;
    return {...scope, revision: row.revision};
  }
  if (Object.keys(row).length !== 6 ||
      !(row.revision === null && row.draft === null ||
        validDraftId(row.revision) && validStudioConfiguration(row.draft))) return null;
  return {...scope, revision: row.revision as string | null, draft: row.draft as StudioConfiguration | null};
}
