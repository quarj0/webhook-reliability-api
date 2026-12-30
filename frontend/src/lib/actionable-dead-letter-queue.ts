import {parseEventPage} from "./activity-read";

export type ActionableQueueRow = {
  id:string; event_type:string; destination_name:string; created_at:string; attempt_count:number; last_http_status:number|null;
};
export type ActionableQueuePage = {count:number; page:number; results:ActionableQueueRow[]; hasNext:boolean; hasPrevious:boolean};
const record=(value:unknown):value is Record<string,unknown> => !!value && typeof value==="object" && !Array.isArray(value);

/** Exact queue marker, server-complete page/cardinality; do not follow upstream links. */
export function parseActionableQueue(value:unknown,page:number):ActionableQueuePage|null {
  if(!Number.isSafeInteger(page)||page<1||page>40001||!record(value)||value.queue!=="dead-letter"||!Array.isArray(value.results))return null;
  const parsed=parseEventPage(value);
  if(!parsed||parsed.results.length>25)return null;
  const offset=(page-1)*25;
  if((page>1&&offset>=parsed.count)||parsed.results.length!==Math.min(25,Math.max(0,parsed.count-offset))||
    (parsed.next!==null)!==(parsed.count>offset+parsed.results.length)||(parsed.previous!==null)!==(page>1))return null;
  if(!value.results.every(item=>record(item)&&item.status==="failed"&&item.transport==="http"))return null;
  const results=parsed.results.map((item,index)=>{
    const raw=value.results as Record<string,unknown>[];
    const status=raw[index].last_http_status;
    return {id:item.id,event_type:item.event_type,destination_name:item.destination_name,created_at:item.created_at,
      attempt_count:item.attempt_count,last_http_status:typeof status==="number"&&Number.isInteger(status)&&status>=100&&status<=599?status:null};
  });
  return {count:parsed.count,page,results,hasNext:parsed.next!==null,hasPrevious:parsed.previous!==null};
}
