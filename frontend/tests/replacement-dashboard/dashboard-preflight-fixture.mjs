// Dedicated test-only TLS upstream for the actual signed Next BFF. Bootstrap
// requires profile + inventory concurrently; each other preflight permits a
// single receipt-bearing inventory, not a second request to an invalid URL.
const projectId = "11111111-1111-4111-8111-111111111111";
const workspaceId = "22222222-2222-4222-8222-222222222222";
const sourceId = "55555555-5555-4555-8555-555555555555";
const projectRoot = "/control/v2/projects/" + projectId + "/";
const invalidProbe = "/control/v2/projects/?environment=hookstride_invalid_environment";
const inventoryPath = "/control/v2/projects/?environment=production";
const profilePath = "/control/v2/me/";
const receiptHeader = "X-Hookstride-Project-Environment";
const user = {id:12, public_id:"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", email:"fixture@example.invalid", first_name:"Fixture", last_name:"User"};
const profile = {user,memberships:[{account_id:workspaceId,account_name:"Fixture",role:"owner"}]};
const inventory = [{id:projectId,account_id:workspaceId,account_name:"Fixture",name:"Scope fixture",slug:"scope-fixture",environment:"production",role:"owner",is_active:true}];
const states = new Map();

const send = (res,status,data,headers={}) => {
  if (!res.destroyed && !res.writableEnded) {res.writeHead(status,headers);res.end(JSON.stringify(data));}
};

export function dashboardPreflightFixture(req,res) {
  const match = /^Bearer whrctl_fixture_preflight_(bootstrap|overview|legacy|wrongmode|unknownversion|duplicate|testingrow|inventory401|inventory403|inventory410|foreign|viewer|navigation|routing|mutation)_([a-f0-9]{16})$/.exec(req.headers.authorization ?? "");
  if (!match) return false;
  const [token,scenario] = match;
  if (!states.has(token)) states.set(token,{responses:new Map(), completed:false, violated:false, timer:null});
  const state=states.get(token), path=req.url;
  const inventoryStatus=scenario==="inventory401"?401:scenario==="inventory403"?403:scenario==="inventory410"?410:200;
  const blocked=inventoryStatus!==200||["legacy","wrongmode","unknownversion","duplicate","testingrow","foreign","viewer"].includes(scenario);
  const answer = (key,response) => {
    if(key===inventoryPath){
      const rows=scenario==="testingrow"?[{...inventory[0],environment:"testing"}]:
        scenario==="viewer"?[{...inventory[0],role:"viewer"}]:inventory;
      const receipt=scenario==="legacy"?{}:{[receiptHeader]:scenario==="wrongmode"?"v1:testing":
        scenario==="unknownversion"?"v2:production":scenario==="duplicate"?["v1:production","v1:production"]:"v1:production"};
      send(response,inventoryStatus,inventoryStatus===200?rows:{detail:"Fixture denied"},inventoryStatus===200?receipt:{});
    }
    else if(key===profilePath)send(response,state.violated?503:200,profile);
  };
  if(path===invalidProbe){state.violated=true;send(res,503,{detail:"Unexpected invalid environment probe"});return true;}
  const required = scenario==="bootstrap"?[inventoryPath,profilePath]:[inventoryPath];
  if(req.method==="GET" && required.includes(path) && scenario!=="navigation" && !state.completed) {
    if(state.responses.has(path)){state.violated=true;send(res,503,{detail:"Fixture duplicate preflight"});return true;}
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
        for(const response of state.responses.values())send(response,503,{detail:"Serialized bootstrap did not pass barrier"});
        state.responses.clear();
      },3000);
    }
    return true;
  }
  if(req.method==="GET" && path===inventoryPath) {
    if(scenario!=="navigation"){state.violated=true;send(res,503,{detail:"Fixture duplicate inventory"});return true;}
    answer(path,res);return true;
  }
  if(req.method==="GET" && path===profilePath){answer(path,res);return true;}
  if(path.startsWith("/control/v2/projects/") && (blocked || (!state.completed && scenario!=="navigation"))){
    state.violated=true;
    send(res,403,{detail:"Scoped resource requested before authorized preflight"});return true;
  }
  if(req.method==="OPTIONS"){send(res,200,{},{"Allow":"GET, POST, DELETE, PATCH"});return true;}
  if(req.method==="DELETE"&&scenario==="mutation"&&path===projectRoot){send(res,204,null);return true;}
  if(req.method==="GET"){
    if(path===projectRoot+"usage/"){send(res,200,{allowance:{events_remaining:37}});return true;}
    if(path===projectRoot+"delivery-metrics/?days=1"){send(res,200,{});return true;}
    if(path===projectRoot+"destinations/?page=1"){send(res,200,{results:[],count:0,next:null,previous:null});return true;}
    if(path===projectRoot+"incoming/sources/?routing=rules&limit=100&offset=0&sort=name"){
      send(res,200,{sources:[],count:0,limit:100,offset:0});return true;
    }
    if(path===projectRoot+"incoming/route-lifecycle/?limit=100&offset=0"){
      send(res,200,{routes:[],count:0,limit:100,offset:0});return true;
    }
    if(path===projectRoot+"incoming/sources/?source_id="+sourceId+"&q="+sourceId+"&limit=1"){
      send(res,200,{sources:[{id:sourceId,name:"Fixture source",provider:"custom",routing:"rules",is_active:true}]});return true;
    }
    if(path===projectRoot+"incoming/sources/"+sourceId+"/lifecycle/"){
      send(res,200,{id:sourceId,revision:"2026-12-28T20:00:00Z",is_active:true,state:"active"});return true;
    }
    if(path.startsWith("/control/v2/security/sessions/?")){send(res,200,{sessions:[],has_more:false,next_page:null});return true;}
  }
  if(req.method==="PATCH"&&scenario==="mutation"&&path===projectRoot+"incoming/sources/"+sourceId+"/lifecycle/"){
    send(res,200,{id:sourceId,revision:"2026-12-28T20:00:01Z",is_active:false,state:"paused"});return true;
  }
  send(res,404,{detail:"Missing fixture route"});return true;
}
