export type PreviewResult = {body:string; bytes:number; payload_format:"envelope"|"raw"|"mapped"; sample_event_id:string; sample_created_at:string};
export function parseDeliveryPreview(value:unknown):PreviewResult|null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const v=value as Record<string,unknown>;
  if(typeof v.body!=="string"||typeof v.bytes!=="number"||!Number.isSafeInteger(v.bytes)||v.bytes<1||v.bytes>65536||new TextEncoder().encode(v.body).length!==v.bytes||
    !["envelope","raw","mapped"].includes(String(v.payload_format))||typeof v.sample_event_id!=="string"||!/^00000000-0000-4000-8000-000000000001$/.test(v.sample_event_id)||
    typeof v.sample_created_at!=="string"||!Number.isFinite(Date.parse(v.sample_created_at)))return null;
  try {JSON.parse(v.body);} catch{return null;}
  return {body:v.body,bytes:v.bytes,payload_format:v.payload_format as PreviewResult["payload_format"],sample_event_id:v.sample_event_id,sample_created_at:v.sample_created_at};
}
export function previewRequest(format:string,mapping:string,eventType:string,sample:string):string|null {
  if (!["envelope","raw","mapped"].includes(format)||!eventType||eventType.length>160||/[^\x20-\x7e]/.test(eventType)||new TextEncoder().encode(sample).length>16384) return null;
  try {
    const payload:unknown=JSON.parse(sample);
    const fieldMap:unknown=format==="mapped"?JSON.parse(mapping):{};
    if(!fieldMap||typeof fieldMap!=="object"||Array.isArray(fieldMap))return null;
    const raw=JSON.stringify({payload_format:format,field_map:fieldMap,event_type:eventType,payload});
    return new TextEncoder().encode(raw).length<=24576?raw:null;
  } catch{return null;}
}
