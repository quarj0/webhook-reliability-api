const uuid=/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const masked=/^(?:whrctl|whrsam)_[a-f0-9]{16}_\.\.\.[A-Za-z0-9_-]{4}$/;
const date=(value:unknown):value is string=>typeof value==="string"&&Number.isFinite(Date.parse(value));
const record=(value:unknown):value is Record<string,unknown>=>!!value&&typeof value==="object"&&!Array.isArray(value);
export type ManagementCredential={id:string;name:string;masked_token:string;status:"active"|"revoked"|"expired";expires_at:string;created_at:string;last_used_at:string|null;revoked_at:string|null};
export function parseManagementCredential(value:unknown):ManagementCredential|null{
  if(!record(value)||typeof value.id!=="string"||!uuid.test(value.id)||
    typeof value.name!=="string"||value.name.length<1||value.name.length>120||
    typeof value.masked_token!=="string"||!masked.test(value.masked_token)||
    (value.status!=="active"&&value.status!=="revoked"&&value.status!=="expired")||
    !date(value.expires_at)||!date(value.created_at)||
    (value.last_used_at!==null&&!date(value.last_used_at))||
    (value.revoked_at!==null&&!date(value.revoked_at)))return null;
  return {id:value.id,name:value.name,masked_token:value.masked_token,status:value.status,expires_at:value.expires_at,
    created_at:value.created_at,last_used_at:value.last_used_at,revoked_at:value.revoked_at};
}
export function parseManagementPage(value:unknown,page:number,size:number){
  if(!record(value)||!Array.isArray(value.tokens)||value.tokens.length>size||typeof value.has_more!=="boolean"||
      value.next_page!==(value.has_more?page+1:null))return null;
  const rows=value.tokens.map(parseManagementCredential);
  if(rows.some(row=>!row)||new Set(rows.map(row=>row?.id)).size!==rows.length)return null;
  return {tokens:rows as ManagementCredential[],has_more:value.has_more,next_page:value.next_page};
}
export function managementPageNumber(value:string|null,defaultValue:number,max:number):number|null{
  if(value===null)return defaultValue;
  if(!/^[1-9][0-9]{0,4}$/.test(value))return null;
  const number=Number(value);return number<=max?number:null;
}
