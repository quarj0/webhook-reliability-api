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

export function studioScopeHeaders(scope: DraftScope | TestingDraftScope): Record<string, string> {
  return {
    "X-Hookstride-Studio-Actor": scope.actor,
    "X-Hookstride-Studio-Workspace": scope.workspace,
    "X-Hookstride-Project-Environment": "v1:" + scope.environment,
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


export type TestingDraftScope = {actor:string; workspace:string; project:string; environment:"testing"};
export type TestingConfiguration = {
  mode:"source"|"destination"; target:string; event_type:string; payload_json:string; http_status:number;
};
export type TestingDraftReceipt = TestingDraftScope & {revision:string|null;draft?:TestingConfiguration|null};

export function testingDraftScope(actor:unknown, workspace:unknown, project:unknown): TestingDraftScope|null {
  return validDraftId(actor)&&validDraftId(workspace)&&validDraftId(project)
    ? {actor,workspace,project,environment:"testing"} : null;
}

export function validTestingStudioConfiguration(value:unknown): value is TestingConfiguration {
  if(!value||typeof value!=="object"||Array.isArray(value))return false;
  const row=value as Record<string,unknown>;
  if(Object.keys(row).length!==5||!validDraftId(row.target)||
    !(row.mode==="source"||row.mode==="destination")||
    typeof row.event_type!=="string"||!/^[-A-Za-z0-9._:]{1,160}$/.test(row.event_type.trim())||
    typeof row.payload_json!=="string"||new TextEncoder().encode(row.payload_json).byteLength>32768||
    typeof row.http_status!=="number"||![200,202,400,401,429,500,503].includes(row.http_status))return false;
  try{
    const payload:unknown=JSON.parse(row.payload_json);
    return Boolean(payload&&typeof payload==="object"&&!Array.isArray(payload));
  }catch{return false;}
}

export function matchedTestingStudioDraft(value:unknown,scope:TestingDraftScope,receiptOnly:boolean):TestingDraftReceipt|null{
  if(!value||typeof value!=="object"||Array.isArray(value))return null;
  const row=value as Record<string,unknown>;
  if(row.project!==scope.project||row.actor!==scope.actor||row.workspace!==scope.workspace||
    row.environment!=="testing")return null;
  if(receiptOnly){
    if(!validDraftId(row.revision)||"draft" in row||Object.keys(row).length!==5)return null;
    return {...scope,revision:row.revision};
  }
  if(Object.keys(row).length!==6||
    !(row.revision===null&&row.draft===null||validDraftId(row.revision)&&validTestingStudioConfiguration(row.draft)))return null;
  return {...scope,revision:row.revision as string|null,draft:row.draft as TestingConfiguration|null};
}


// Only a fixed backend rollback receipt authorizes a retry. A generic 503,
// timeout, invalid response or dropped connection is never retried for PUT.
export async function fetchStudioPreference(url:string, options:RequestInit):Promise<Response>{
  for(let attempt=0;;attempt++){
    const response=await fetch(url,options);
    if(attempt>=2||response.status!==503)return response;
    const body=await response.clone().json().catch(()=>null);
    if(body?.code!=="STUDIO_DRAFT_BUSY")return response;
    await new Promise<void>(resolve=>setTimeout(resolve,attempt===0?250:750));
    options.signal?.throwIfAborted();
  }
}

export type TestingPending = {id:string; draft:string};
export async function testingDraftFingerprint(configuration:TestingConfiguration):Promise<string>{
  const input=JSON.stringify([configuration.mode,configuration.target,configuration.event_type,
    configuration.payload_json,configuration.http_status]);
  const digest=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(input));
  return Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,"0")).join("");
}
export function parseTestingPending(raw:string|null):TestingPending|null{
  if(!raw)return null;
  try{
    const value=JSON.parse(raw);
    if(value&&Object.keys(value).length===2&&validDraftId(value.id)&&
      typeof value.draft==="string"&&/^[a-f0-9]{64}$/.test(value.draft))return value;
  }catch{}
  return null;
}
