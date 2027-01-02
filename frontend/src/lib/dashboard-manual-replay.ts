import { isDeliveryID } from "./activity-read";
export type ReplayCapabilities = {manual_available:boolean;available:boolean;included:boolean;max_batch:number;runtime:"go"|"django";receipt_protocol?:"django-v1"};
export type ReplayReceipt = {source_id:string;status:number;id?:string;code?:string};
export function parseReplayCapabilities(value:unknown):ReplayCapabilities|null {
  if (!value || typeof value!=="object") return null;
  const row=value as Partial<ReplayCapabilities>;
  // Older Django deployments lack per-item receipts. Expose their plan
  // information without authorizing an incompatible metered write.
  if(row.runtime==="django" && row.max_batch===100 &&
     typeof row.included==="boolean" && typeof row.manual_available==="boolean" &&
     typeof row.available==="boolean" && (!row.available || (row.included && row.manual_available)))
    return row.receipt_protocol === "django-v1" && row.manual_available
      ? {runtime:"django",receipt_protocol:"django-v1",max_batch:100,included:row.included,manual_available:true,available:row.available}
      : {runtime:"django",max_batch:100,included:row.included,manual_available:false,available:false};
  if(row.runtime!=="go" || typeof row.manual_available!=="boolean" ||
     typeof row.available!=="boolean" || typeof row.included!=="boolean" ||
     row.max_batch!==25 || (row.available && (!row.included || !row.manual_available))) return null;
  return {runtime:"go",manual_available:row.manual_available,available:row.available,
    included:row.included,max_batch:row.max_batch};
}
const failures = new Set(["EVENT_NOT_FOUND","EVENT_NOT_REPLAYABLE","EVENT_QUOTA_EXCEEDED","UNAUTHORIZED","IDEMPOTENCY_KEY_CONFLICT","DESTINATION_UNAVAILABLE","REPLAY_UNCONFIRMED"]);
// Only exact, definitive Go rejections can release a pending batch.
// A conflict, transport failure or unknown status/code pair needs reconciliation.
export function replayRejection(row:ReplayReceipt):string|null {
  switch (row.status + "/" + row.code) {
    case "404/EVENT_NOT_FOUND": return "The original event is no longer available.";
    case "409/EVENT_NOT_REPLAYABLE": return "This event is no longer eligible for replay.";
    case "400/DESTINATION_UNAVAILABLE": return "Check the destination before retrying.";
    case "429/EVENT_QUOTA_EXCEEDED": return "Check available credits in Billing & Quota before retrying.";
    case "401/UNAUTHORIZED": return "Check your project access before retrying.";
    default: return null;
  }
}

export function parseReplayReceipt(value:unknown, source:string):ReplayReceipt|null {
  if (!value || typeof value!=="object") return null;
  const row=value as Partial<ReplayReceipt>;
  if(row.source_id!==source || !isDeliveryID(source) || !Number.isInteger(row.status)) return null;
  if(row.status===200||row.status===201) {
    if(!isDeliveryID(row.id)||row.id===source) return null;
    return {source_id:source,id:row.id,status:row.status};
  }
  if(![400,401,404,409,429,503].includes(row.status??0)||typeof row.code!=="string"||
      !failures.has(row.code)||row.id!==undefined) return null;
  return {source_id:source,status:row.status!,code:row.code};
}
export function parseReplayBatch(value:unknown,sources:string[]):ReplayReceipt[]|null {
  if(!value||typeof value!=="object" || !("results" in value) || !Array.isArray(value.results) ||
    value.results.length!==sources.length) return null;
  const rows=value.results.map((entry,i)=>parseReplayReceipt(entry,sources[i]));
  if(rows.some(row=>!row))return null;
  const receipts=rows as ReplayReceipt[];
  if(!("queued" in value)||value.queued!==receipts.filter(r=>r.id).length)return null;
  return receipts;
}


// Browser persistence is limited to validated opaque replay UUIDs, never event
// objects, billing records, payloads, recipient details, or credentials.
type PendingReplay = {key:string; ids:string[]};
export function canonicalPendingReplay(value:unknown):PendingReplay|null {
  if(!value || typeof value!=="object") return null;
  const row=value as Partial<PendingReplay>;
  if(!isDeliveryID(row.key)||!Array.isArray(row.ids)||row.ids.length<1||row.ids.length>25||
      new Set(row.ids).size!==row.ids.length||!row.ids.every(isDeliveryID)) return null;
  return {key:row.key,ids:[...row.ids]};
}
export function replayStorageScope(identity:unknown, project:unknown, scope:unknown):string {
  if(typeof identity!=="string" || !isDeliveryID(project) || scope!=="Production:"+project) return "";
  const [user,workspace,extra]=identity.split(":");
  if(extra!==undefined || (!/^[1-9][0-9]{0,19}$/.test(user) && !isDeliveryID(user)) || !isDeliveryID(workspace))return "";
  return "hookstride:manual-replay:v1:"+user+":"+workspace+":Production:"+project;
}
export function storePendingReplay(storage:Storage, key:string, candidate:unknown):void {
  const pending=canonicalPendingReplay(candidate);
  if(!pending)throw Error("Invalid pending replay request");
  storage.setItem(key,JSON.stringify({key:pending.key,ids:pending.ids}));
}


// Service readiness and scoped role are separate from commercial inclusion.
// An absent receipt is not evidence of an unavailable plan or an operator gate.
export function replayReadinessMessage(
  value: unknown, role: unknown, bulk: boolean,
): string | null {
  if (typeof role === "string" && !["owner", "admin", "developer"].includes(role))
    return "Replay requires a workspace developer, admin or owner role.";
  const capability = parseReplayCapabilities(value);
  if (!capability)
    return "Replay service readiness could not be confirmed. Try again later.";
  if (capability.runtime === "django" && !capability.receipt_protocol)
    return "Dashboard replay is unavailable for this project because its delivery service cannot confirm individual replay receipts. No plan upgrade is needed for manual replay.";
  if (!capability.manual_available)
    return "Manual replay is included on every plan, but the replay service is currently unavailable. An upgrade is not required to restore it.";
  if (bulk && capability.included && !capability.available)
    return "Bulk replay is included on your plan, but the service is currently unavailable. Try again later.";
  return null;
}

// Accepted source IDs are a browser-tab duplicate-charge guard, not a claim
// that the events are delivered or no longer present in the authoritative DLQ.
export function canonicalAcceptedReplayIDs(value: unknown): string[] | null {
  if(!Array.isArray(value)||value.length>10_000||new Set(value).size!==value.length||!value.every(isDeliveryID))return null;
  return [...value];
}
