import { isDeliveryID } from "./activity-read";
export type ReplayCapabilities = {manual_available:boolean;available:boolean;included:boolean;max_batch:number;runtime:"go"};
export type ReplayReceipt = {source_id:string;status:number;id?:string;code?:string};
export function parseReplayCapabilities(value:unknown):ReplayCapabilities|null {
  if (!value || typeof value!=="object") return null;
  const row=value as Partial<ReplayCapabilities>;
  if(row.runtime!=="go" || typeof row.manual_available!=="boolean" ||
     typeof row.available!=="boolean" || typeof row.included!=="boolean" ||
     row.max_batch!==25 || (row.available && (!row.included || !row.manual_available))) return null;
  return {runtime:"go",manual_available:row.manual_available,available:row.available,
    included:row.included,max_batch:row.max_batch};
}
const failures = new Set(["EVENT_NOT_FOUND","EVENT_NOT_REPLAYABLE","EVENT_QUOTA_EXCEEDED","UNAUTHORIZED","IDEMPOTENCY_KEY_CONFLICT","DESTINATION_UNAVAILABLE","REPLAY_UNCONFIRMED"]);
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
