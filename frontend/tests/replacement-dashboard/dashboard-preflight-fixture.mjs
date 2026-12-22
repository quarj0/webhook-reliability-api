// Dedicated test-only TLS upstream for an actual signed Next BFF concurrency
// test. A serialized preflight cannot satisfy the barrier and returns 503.
const projectId = "11111111-1111-4111-8111-111111111111";
const workspaceId = "22222222-2222-4222-8222-222222222222";
const projectRoot = "/control/v2/projects/" + projectId + "/";
const gatePath = "/control/v2/projects/?environment=hookstride_invalid_environment";
const inventoryPath = "/control/v2/projects/?environment=production";
const profilePath = "/control/v2/me/";
const user = {id:12, public_id:"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", email:"fixture@example.invalid", first_name:"Fixture", last_name:"User"};
const profile = {user,memberships:[{account_id:workspaceId,account_name:"Fixture",role:"owner"}]};
const inventory = [{id:projectId,account_id:workspaceId,account_name:"Fixture",name:"Scope fixture",slug:"scope-fixture",environment:"production",role:"owner",is_active:true}];
const states = new Map();

const send = (res,status,data,headers={}) => {
  if (!res.destroyed && !res.writableEnded) {res.writeHead(status,headers);res.end(JSON.stringify(data));}
};

export function dashboardPreflightFixture(req,res) {
  const match = /^Bearer whrctl_fixture_preflight_(bootstrap|overview|legacy|gate401|gate403|gate410|inventory403|inventory410|foreign|navigation)_([a-f0-9]{16})$/.exec(req.headers.authorization ?? "");
  if (!match) return false;
  const [token,scenario] = match;
  if (!states.has(token)) states.set(token,{responses:new Map(), completed:false, violated:false, timer:null});
  const state=states.get(token), path=req.url;
  const gateStatus = scenario==="legacy"?200:scenario==="gate401"?401:scenario==="gate403"?403:scenario==="gate410"?410:400;
  const inventoryStatus=scenario==="inventory403"?403:scenario==="inventory410"?410:200;
  const blocked=gateStatus!==400||inventoryStatus!==200||scenario==="foreign";
  const answer = (key,response) => {
    if(key===gatePath)send(response,gateStatus,gateStatus===400?{environment:["Invalid environment"]}:{detail:"Fixture denied"});
    else if(key===inventoryPath)send(response,inventoryStatus,inventoryStatus===200?inventory:{detail:"Fixture denied"});
    else if(key===profilePath)send(response,state.violated?503:200,profile);
  };
  const required = scenario==="bootstrap"?[gatePath,inventoryPath,profilePath]:[gatePath,inventoryPath];
  if(req.method==="GET" && required.includes(path) && scenario!=="navigation" && !state.completed) {
    if(state.responses.has(path)){send(res,503,{detail:"Fixture duplicate preflight"});return true;}
    state.responses.set(path,res);
    if(required.every(key=>state.responses.has(key))){
      clearTimeout(state.timer);
      state.completed=true;
      for(const [key,response] of state.responses)answer(key,response);
      state.responses.clear();
    } else if(!state.timer) {
      state.timer=setTimeout(()=>{
        state.completed=true;
        state.violated=true;
        for(const response of state.responses.values())send(response,503,{detail:"Serialized preflight did not pass barrier"});
        state.responses.clear();
      },3000);
    }
    return true;
  }
  if(req.method==="GET" && [gatePath,inventoryPath,profilePath].includes(path)){
    answer(path,res);return true;
  }
  if(path.startsWith("/control/v2/projects/") && (blocked || (!state.completed && scenario!=="navigation"))){
    state.violated=true;
    send(res,403,{detail:"Scoped resource requested before authorized preflight"});return true;
  }
  if(req.method==="OPTIONS"){send(res,200,{},{"Allow":"GET, POST, DELETE, PATCH"});return true;}
  if(req.method==="GET"){
    if(path===projectRoot+"usage/"){send(res,200,{allowance:{events_remaining:37}});return true;}
    if(path===projectRoot+"delivery-metrics/?days=1"){send(res,200,{});return true;}
    if(path===projectRoot+"destinations/?page=1"){send(res,200,{results:[],count:0,next:null,previous:null});return true;}
    if(path.startsWith("/control/v2/security/sessions/?")){send(res,200,{sessions:[],has_more:false,next_page:null});return true;}
  }
  send(res,404,{detail:"Missing fixture route"});return true;
}
