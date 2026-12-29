// Loopback-only fake upstream; no real caller, secret, or API destination.
import {randomUUID} from "node:crypto";
const project="11111111-1111-1111-1111-111111111111", workspace="22222222-2222-2222-2222-222222222222";
const actor="70ab5928-40d4-4d30-8f20-9f75851fc912", otherActor="85ab5928-40d4-4d30-8f20-9f75851fc912";
const tokens=new Map([
  ["Bearer whrctl_studio_draft_fixture_owner_a",actor],
  ["Bearer whrctl_studio_draft_fixture_owner_a2",actor],
  ["Bearer whrctl_fixture_new_owner_session",actor],
  ["Bearer whrctl_fixture_other_owner",otherActor],
  ["Bearer whrctl_studio_draft_fixture_owner_b",otherActor],
]);
const drafts=new Map();

export async function studioDraftFixture(request,response){
  const user=tokens.get(request.headers.authorization);
  if(!user)return false;
  const reply=(status,body)=>{response.statusCode=status;response.end(JSON.stringify(body));return true;};
  if(request.method==="GET"&&request.url==="/control/v2/me/")
    return reply(200,{user:{id:12,public_id:user,email:"fixture@example.invalid",first_name:"Fixture",last_name:"Owner"}});
  if(request.url!==`/control/v2/projects/${project}/studio-draft/`)return reply(404,{});
  if(request.headers["x-hookstride-studio-actor"]!==user||
     request.headers["x-hookstride-studio-workspace"]!==workspace||
     request.headers["x-hookstride-project-environment"]!=="v1:production"||
     request.headers["x-hookstride-delivery-key"])return reply(403,{});
  const scope={actor:user,workspace,project,environment:"production"};
  const saved=drafts.get(user);
  if(request.method==="GET")return reply(200,{...scope,revision:saved?.revision??null,draft:saved?.draft??null});
  if(request.method!=="PUT")return reply(405,{});
  let raw="";
  for await(const chunk of request)raw+=chunk;
  const {revision:expected,...draft}=JSON.parse(raw);
  if(Object.keys(draft).sort().join(",")!=="destination,event_type,payload_json")return reply(400,{});
  if(String(draft.payload_json).includes("whrks_"))return reply(400,{
    code:"STUDIO_CREDENTIAL_NOT_SAVED",unsafe_fixture_echo:draft.payload_json,
  });
  if(expected!==(saved?.revision??null))return reply(409,{});
  const revision=randomUUID();
  drafts.set(user,{revision,draft});
  return reply(200,{...scope,revision});
}
