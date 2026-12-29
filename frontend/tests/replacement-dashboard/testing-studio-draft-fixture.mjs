import {randomUUID} from "node:crypto";
const actor="81111111-1111-4111-8111-111111111111",workspace="11111111-1111-1111-1111-111111111111",
  project="22222222-2222-2222-2222-222222222222";
const drafts=new Map();
const identities=new Map([
  ["Bearer whrctl_testing_draft_fixture_owner",actor],
  ["Bearer whrctl_fixture_new_testing_owner_session",actor],
  ["Bearer whrctl_fixture_other_testing_owner","81111111-1111-4111-8111-222222222222"],
]);
export async function testingStudioDraftFixture(request,response){
  const user=identities.get(request.headers.authorization);
  if(!user)return false;
  const reply=(status,body)=>{response.statusCode=status;response.end(JSON.stringify(body));return true;};
  if(request.method==="GET"&&request.url==="/control/v2/me/")
    return reply(200,{user:{id:12,public_id:user,email:"fixture@example.invalid",first_name:"Fixture",last_name:"Owner"}});
  if(request.url===`/control/v2/testing/workspaces/${workspace}/projects/${project}/events/`&&request.method==="POST"){
    if(request.headers["x-hookstride-studio-actor"]!==user||
      request.headers["x-hookstride-studio-workspace"]!==workspace||
      request.headers["x-hookstride-project-environment"]!=="v1:testing")return reply(403,{});
    return reply(409,{}); // Fixture acknowledgement only, never simulate delivery.
  }
  if(request.url!==`/control/v2/testing/workspaces/${workspace}/projects/${project}/studio-draft/`)return reply(404,{});
  if(request.headers["x-hookstride-studio-actor"]!==user||
    request.headers["x-hookstride-studio-workspace"]!==workspace||
    request.headers["x-hookstride-project-environment"]!=="v1:testing")return reply(403,{});
  const scope={actor:user,workspace,project,environment:"testing"};
  const saved=drafts.get(user);
  if(request.method==="GET")return reply(200,{...scope,revision:saved?.revision??null,draft:saved?.draft??null});
  if(request.method!=="PUT")return reply(405,{});
  let raw="";
  for await(const chunk of request)raw+=chunk;
  const {revision:expected,...draft}=JSON.parse(raw);
  if(Object.keys(draft).sort().join(",")!=="event_type,http_status,mode,payload_json,target")return reply(400,{});
  if(String(draft.payload_json).includes("whsec_"))return reply(400,{
    code:"STUDIO_CREDENTIAL_NOT_SAVED",unsafe_fixture_echo:draft.payload_json,
  });
  if(expected!==(saved?.revision??null))return reply(409,{});
  const revision=randomUUID();drafts.set(user,{revision,draft});
  return reply(200,{...scope,revision});
}
