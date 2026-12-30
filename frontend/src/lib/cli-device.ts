const uuid=/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const code=/^[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}$/;
const roles=["owner","admin","developer","contributor","viewer"] as const;
type Role=typeof roles[number];
export const validCliCode=(value:unknown):value is string=>typeof value==="string"&&code.test(value);
export const validCliWorkspace=(value:unknown):value is string=>typeof value==="string"&&uuid.test(value);
const record=(value:unknown):value is Record<string,unknown>=>!!value&&typeof value==="object"&&!Array.isArray(value);
const clean=(value:unknown,max:number):value is string=>typeof value==="string"&&value.trim().length>0&&value.length<=max&&!/[\u0000-\u001f\u007f]/.test(value);
export type CliWorkspace={id:string;name:string;role:Role};
export type CliInspection={user_code:string;expires_at:string;actor:{id:string;email:string};workspaces:CliWorkspace[];permission:"workspace_project_management"};
export type CliDecision={user_code:string;decision:"deny"}|{user_code:string;decision:"approve";workspace_id:string};
export function parseCliInspection(value:unknown,expectedCode:string,now=Date.now()):CliInspection|null{
  if(!record(value)||value.user_code!==expectedCode||!validCliCode(value.user_code)||
    value.permission!=="workspace_project_management"||typeof value.expires_at!=="string"||
    !Number.isFinite(Date.parse(value.expires_at))||Date.parse(value.expires_at)<=now||
    Date.parse(value.expires_at)>now+600_000||
    !record(value.actor)||!validCliWorkspace(value.actor.id)||!clean(value.actor.email,254)||
    !Array.isArray(value.workspaces)||value.workspaces.length>100)return null;
  const workspaces:CliWorkspace[]=[];
  for(const item of value.workspaces){
    if(!record(item)||!validCliWorkspace(item.id)||!clean(item.name,200)||!roles.includes(item.role as Role))return null;
    workspaces.push({id:item.id,name:item.name,role:item.role as Role});
  }
  if(new Set(workspaces.map(item=>item.id.toLowerCase())).size!==workspaces.length)return null;
  // No credential, private device code, or arbitrary server fields can escape.
  return {user_code:value.user_code,expires_at:value.expires_at,actor:{id:value.actor.id,email:value.actor.email},
    workspaces,permission:"workspace_project_management"};
}
export function parseCliDecision(value:unknown):CliDecision|null{
  if(!record(value)||!validCliCode(value.user_code))return null;
  if(value.decision==="deny"&&Object.keys(value).length===2)return {user_code:value.user_code,decision:"deny"};
  if(value.decision==="approve"&&Object.keys(value).length===3&&validCliWorkspace(value.workspace_id))return {user_code:value.user_code,decision:"approve",workspace_id:value.workspace_id};
  return null;
}
export function parseCliInspectInput(value:unknown):{user_code:string}|null{
  return record(value)&&Object.keys(value).length===1&&validCliCode(value.user_code)?{user_code:value.user_code}:null;
}
