// Real BFF -> certificate-verified loopback control API. Synthetic fixture only.
const project="11111111-1111-1111-1111-111111111111";
const workspace="22222222-2222-2222-2222-222222222222";
const destination="33333333-3333-4333-8333-333333333333";
const root="/control/v2/projects/"+project+"/";
const sessions=new Map();
const reply=(res,status,value,headers={})=>{res.writeHead(status,headers);res.end(JSON.stringify(value));};

export async function destinationRegistrationReplayFixture(req,res) {
  const match=/^Bearer whrctl_registration_replay_(team|flex|free|unavailable|viewer|inherit)_([a-f0-9]{16})$/.exec(req.headers.authorization??"");
  if(!match)return false;
  const [token,scenario]=match;
  if(!sessions.has(token))sessions.set(token,{item:null,policy:null});
  const state=sessions.get(token);
  const plan=scenario==="flex"?"flex":scenario==="free"?"free":"team";
  const role=scenario==="viewer"?"viewer":"owner";
  const included=plan!=="free", available=included&&scenario!=="unavailable";
  const cap=plan==="team"?10:plan==="flex"?3:0;
  const triggers=available?(plan==="team"?["successful_delivery","scheduled_sweeps"]:["successful_delivery"]):[];
  const policy={included,available,default_enabled:included,window_hours:48,max_replays_per_event:1,
    trigger:"successful_delivery",eligible_failure:"receiver_http_5xx",configurable:available,
    plan_max_replays_per_event:cap,available_triggers:triggers,destinations:state.policy?[state.policy]:[]};
  if(req.method==="GET"&&req.url==="/control/v2/me/"){
    reply(res,200,{user:{id:12,public_id:"70ab5928-40d4-4d30-8f20-9f75851fc912",email:"fixture@example.invalid",first_name:"Registration",last_name:"Fixture"},
      memberships:[{account_id:workspace,account_name:"Fixture",role}]});return true;
  }
  if(req.method==="GET"&&req.url==="/control/v2/projects/?environment=production"){
    reply(res,200,[{id:project,account_id:workspace,account_name:"Fixture",name:"Project",slug:"project",
      role,environment:"production",is_active:true,workspace_plan_features:{version:1,plan,included:{automatic_replay:included}}}],
      {"X-Hookstride-Project-Environment":"v1:production"});return true;
  }
  if(req.method==="OPTIONS"){reply(res,200,{},{"Allow":"GET, POST, PATCH, DELETE"});return true;}
  if(req.method==="GET"&&req.url===root+"recovery-settings/"){reply(res,200,policy);return true;}
  if(req.method==="GET"&&req.url===root+"usage/"){
    reply(res,200,{allowance:{effective_plan:plan,events_remaining:37,event_quota:50000}});return true;
  }
  if(req.method==="GET"&&req.url===root+"destinations/?page=1"){
    const results=state.item?[state.item]:[];
    reply(res,200,{results,count:results.length,next:null,previous:null},
      {"X-Hookstride-Polling-Consumer-Group-Limit":"1"});return true;
  }
  if(req.method==="POST"&&req.url===root+"destinations/"){
    let raw="";for await(const part of req)raw+=part;
    const body=JSON.parse(raw);
    const expected={name:"Registration fixture",url:"https://receiver.example.invalid/hook",
      ...(scenario==="team"?{auto_replay_enabled:true,auto_replay_trigger:"scheduled_sweeps",auto_replay_max_replays:7}
        : scenario==="flex"?{auto_replay_enabled:false}:{})};
    // A second POST, foreign role, unsupported shape or invalid forwarded
    // setting is conspicuously a backend fixture failure, not an accepted row.
    if(state.item || !["team","flex","inherit"].includes(scenario) ||
      Object.keys(body).length!==Object.keys(expected).length ||
      Object.keys(expected).some(k=>body[k]!==expected[k])){
      reply(res,418,{detail:"Unexpected fixture mutation"});return true;
    }
    state.item={id:destination,name:body.name,url:body.url,transport:"http",signing_protocol:"hookstride_hmac",
      is_active:true,auto_replay_available:available,auto_replay_enabled:body.auto_replay_enabled!==false};
    state.policy={id:destination,name:body.name,active:true,enabled:state.item.auto_replay_enabled,effective:false,
      trigger:body.auto_replay_trigger??"successful_delivery",max_replays_per_event:body.auto_replay_max_replays??1};
    reply(res,201,{destination:state.item,signing_secret:"fixture-only-never-disclose"});return true;
  }
  reply(res,404,{detail:"Missing fixture route"});return true;
}
