import {randomUUID} from "node:crypto";
const actor="81111111-1111-1111-1111-111111111111",workspace="11111111-1111-1111-1111-111111111111",
  project="22222222-2222-2222-2222-222222222222";
let saved=null;
export async function testingStudioDraftFixture(request,response){
  if(request.headers.authorization!=="Bearer whrctl_testing_draft_fixture_owner")return false;
  const reply=(status,body)=>{response.statusCode=status;response.end(JSON.stringify(body));return true;};
  if(request.url!==`/control/v2/testing/workspaces/${workspace}/projects/${project}/studio-draft/`)return reply(404,{});
  if(request.headers["x-hookstride-studio-actor"]!==actor||
    request.headers["x-hookstride-studio-workspace"]!==workspace||
    request.headers["x-hookstride-project-environment"]!=="v1:testing")return reply(403,{});
  const scope={actor,workspace,project,environment:"testing"};
  if(request.method==="GET")return reply(200,{...scope,revision:saved?.revision??null,draft:saved?.draft??null});
  if(request.method!=="PUT")return reply(405,{});
  let raw="";
  for await(const chunk of request)raw+=chunk;
  const {revision:expected,...draft}=JSON.parse(raw);
  if(Object.keys(draft).sort().join(",")!=="event_type,http_status,mode,payload_json,target")return reply(400,{});
  if(expected!==(saved?.revision??null))return reply(409,{});
  const revision=randomUUID();saved={revision,draft};
  return reply(200,{...scope,revision});
}
