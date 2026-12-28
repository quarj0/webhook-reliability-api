// Test-only loopback peer, with an exact scoped allowance receipt and no live access.
const project = "11111111-1111-4111-8111-111111111111";
const workspace = "22222222-2222-4222-8222-222222222222";
const profile = {user:{id:12,public_id:"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",email:"allowance@example.invalid",first_name:"Allowance",last_name:"Fixture"},
  memberships:[{account_id:workspace,account_name:"Allowance fixture",role:"owner"}]};
const inventory = [{id:project,account_id:workspace,name:"Quota project",slug:"quota-project",role:"owner",
  environment:"production",is_active:true}];
const observations = new Map();

function allowance(scenario, used, live, observedAt) {
  const flex=scenario==="flex";
  return {effective_plan:flex?"flex":"team",allowance_type:flex?"credits":"monthly",
    allowance_window:flex?"credits":"prepaid_period",event_quota:flex?null:250000,
    events_remaining:flex?null:0,flex_credits_remaining:flex?40:null,
    workspace_flex_credits_remaining:flex?100-used:null,workspace_monthly_events:0,
    workspace_events_accepted:12,workspace_go_events_reconciled:12,workspace_go_events_reserved:250000,
    workspace_go_usage_observed_at:observedAt,workspace_allowance_observation_version:1,
    workspace_allowance_live:live,workspace_allowance_calendar_used:0,
    workspace_allowance_observation_basis:live===null?null:"5".repeat(64),
    team_periods:flex?[]:[{start:"2026-12-01T12:00:00Z",end:"2026-12-31T12:00:00Z",limit:250000,used,remaining:0}]};
}

export function workspaceAllowanceFixture(req,res) {
  const token=req.headers.authorization ?? "";
  const match=/^Bearer whrctl_fixture_workspace_allowance_(live|stale|deny|flex|legacy)_([a-f0-9]{16})$/.exec(token);
  if(!match)return false;
  const scenario=match[1], url = new URL(req.url,"https://fixture.invalid");
  const send=(status,data)=>{res.statusCode=status;res.end(JSON.stringify(data));};
  if(req.method!=="GET" && req.method!=="OPTIONS"){send(405,{});return true;}
  if(req.method==="OPTIONS"){res.setHeader("Allow","GET, POST, DELETE, PATCH");send(200,{});return true;}
  if(url.pathname==="/control/v2/me/"){send(200,scenario==="legacy"?{...profile,user:{...profile.user,public_id:null}}:profile);return true;}
  if(url.pathname==="/control/v2/projects/"){
    const mode=url.searchParams.get("environment");
    if(mode==="production"){res.setHeader("X-Hookstride-Project-Environment","v1:production");send(200,inventory);}
    else if(mode==="testing"){res.setHeader("X-Hookstride-Project-Environment","v1:testing");send(200,[]);}
    else send(400,{environment:["Invalid environment"]});
    return true;
  }
  if(url.pathname==="/control/v2/projects/"+project+"/usage/"){
    send(200,{allowance:allowance(scenario,12,null,"2026-12-28T20:00:00Z")});return true;
  }
  if(url.pathname==="/control/v2/projects/"+project+"/allowance/"){
    const n=(observations.get(token)??0)+1;observations.set(token,n);
    if(scenario==="deny"&&n>=2){send(403,{detail:"No current membership."});return true;}
    const live=scenario!=="stale"||n===1;
    send(200,{project,workspace,environment:"production",
      allowance:allowance(scenario,n===1?17:live?18:12,live,live?new Date().toISOString():"2026-12-28T20:45:00Z")});
    return true;
  }
  if(url.pathname.startsWith("/control/v2/projects/")){send(404,{});return true;}
  if(url.pathname==="/control/v2/security/sessions/"||url.pathname==="/control/v2/auth/sessions/"){
    send(200,{sessions:[],has_more:false,next_page:null});return true;
  }
  send(404,{});return true;
}
