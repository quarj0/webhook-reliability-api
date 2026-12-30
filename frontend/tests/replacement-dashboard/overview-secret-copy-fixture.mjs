// Synthetic HTTPS control-plane peer for the actual dashboard BFF. No real
// secret, email, account, project, destination, or delivery is contacted.
export const overviewSecretProject="11111111-1111-4111-8111-111111111111";
export const overviewSecretSecond="44444444-4444-4444-8444-444444444444";
export const overviewSecretDestination="33333333-3333-4333-8333-333333333333";
export const overviewSecretPolling="55555555-5555-4555-8555-555555555555";
export const overviewSecretUnknown="66666666-6666-4666-8666-666666666666";
export const overviewSecretA="whsec_synthetic_overview_actor_a";
export const overviewSecretB="whsec_synthetic_overview_actor_b";
const workspace="22222222-2222-4222-8222-222222222222";
const actorA="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",actorB="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const revision="2026-12-29T00:00:00Z",challenge="77777777-7777-4777-8777-777777777777";
const states=new Map();
const send=(response,status,body,headers={})=>{if(!response.destroyed&&!response.writableEnded){response.writeHead(status,headers);response.end(JSON.stringify(body));}};
export async function overviewSecretCopyFixture(request,response){
  const token=request.headers.authorization??"";
  const match=/^Bearer whrctl_fixture_overviewsecret_(fresh|totp|email|viewer|denied|wrongreceipt|actorb|legacy|switch)_([a-f0-9]{16})$/.exec(token);
  if(!match)return false;
  const scenario=match[1],role=scenario==="viewer"?"viewer":"owner";
  const actor=scenario==="actorb"?actorB:actorA,secret=scenario==="actorb"?overviewSecretB:overviewSecretA;
  const url=new URL(request.url,"https://fixture.invalid");
  if(!states.has(token))states.set(token,{challenge:false});
  const state=states.get(token);
  if(request.method==="GET"&&url.pathname==="/control/v2/me/"){
    send(response,200,{user:{id:scenario==="actorb"?13:12,...(scenario==="legacy"?{}:{public_id:actor}),
      email:scenario==="actorb"?"actor-b@example.invalid":"actor-a@example.invalid",first_name:scenario==="actorb"?"Second":"First",last_name:"Actor"},
      memberships:[{account_id:workspace,account_name:"Overview secret workspace",role}]});return true;
  }
  if(request.method==="GET"&&url.pathname==="/control/v2/projects/"){
    if(url.searchParams.get("environment")!=="production"){send(response,400,{});return true;}
    const first={id:overviewSecretProject,account_id:workspace,account_name:"Overview secret workspace",name:"Overview secret project",slug:"overview-secret",environment:"production",role,is_active:true};
    send(response,200,scenario==="switch"?[first,{...first,id:overviewSecretSecond,name:"Second project",slug:"second"}]:[first],
      {"X-Hookstride-Project-Environment":"v1:production"});return true;
  }
  const scoped=/^\/control\/v2\/projects\/([a-f0-9-]+)\/(.*)$/.exec(url.pathname);
  if(!scoped||!(scoped[1]===overviewSecretProject||scenario==="switch"&&scoped[1]===overviewSecretSecond)){send(response,404,{});return true;}
  const [,project,path]=scoped;
  if(request.method==="OPTIONS"){send(response,200,{},{"Allow":role==="viewer"?"GET":"GET, POST, PATCH, DELETE"});return true;}
  if(request.method==="POST"){
    let raw="";for await(const chunk of request)raw+=chunk;
    const body=JSON.parse(raw);
    if(role==="viewer"||scenario==="denied"){send(response,403,{});return true;}
    if(project!==overviewSecretProject){send(response,404,{});return true;}
    if(path==="destinations/"+overviewSecretDestination+"/dashboard-secret-challenge/"){
      if(!["totp","email"].includes(scenario)||JSON.stringify(body)!==JSON.stringify({operation:"reveal",expected_updated_at:revision})){
        send(response,418,{detail:"Unexpected synthetic challenge scope/body"});return true;
      }
      state.challenge=true;send(response,201,{challenge,method:scenario,expires_in:300});return true;
    }
    if(path==="destinations/"+overviewSecretDestination+"/dashboard-reveal-secret/"){
      if(["totp","email"].includes(scenario)){
        if(Object.keys(body).length===0){send(response,403,{code:"DESTINATION_REAUTH_REQUIRED",method:scenario});return true;}
        const valid=state.challenge&&Object.keys(body).length===2&&body.challenge===challenge&&body.code===(scenario==="totp"?"123456":"12345678");
        if(!valid){send(response,403,{});return true;}
        state.challenge=false;
      }else if(Object.keys(body).length!==0){send(response,418,{});return true;}
      send(response,200,{endpoint:scenario==="wrongreceipt"?overviewSecretPolling:overviewSecretDestination,signing_secret:secret});return true;
    }
    send(response,404,{});return true;
  }
  if(request.method==="GET"&&path==="destinations/"){
    const rows=project===overviewSecretSecond?[]:[
      {id:overviewSecretDestination,name:"HTTP fixture receiver",url:"https://receiver.example.invalid/hook",is_active:true,transport:"http",
        signing_protocol:"hookstride_hmac",updated_at:revision,auto_replay_available:false,auto_replay_enabled:false,
        // An upstream accidentally including plaintext must still be redacted by the BFF.
        signing_secret:secret},
      {id:overviewSecretPolling,name:"Polling fixture receiver",url:"",is_active:true,transport:"polling",signing_protocol:null,
        auto_replay_available:false,auto_replay_enabled:false,updated_at:revision},
      {id:overviewSecretUnknown,name:"Legacy unknown transport",url:"https://legacy.example.invalid/hook",is_active:true,updated_at:revision},
    ];
    send(response,200,{results:rows,count:rows.length,next:null,previous:null});return true;
  }
  if(request.method==="GET"&&path==="usage/"){
    send(response,200,{allowance:{effective_plan:"free",event_quota:50000,events_remaining:49999}});return true;
  }
  if(request.method==="GET"&&path==="delivery-metrics/"){
    send(response,200,{window:{days:1,start:"2026-12-28T10:00:00Z",end:"2026-12-29T10:00:00Z"},
      events:{total:0,delivered:0,failed:0,pending:0,recovered_after_retry:0,terminal_success_rate:0},
      attempts:{total:0,succeeded:0,mean_duration_ms:null},queue:{retrying:0,failed:0,pending:0,due_pending:0,scheduled_pending:0,
        delivering:0,active_leases:0,expired_leases:0,oldest_pending_age_seconds:null,oldest_due_wait_seconds:null,oldest_expired_lease_age_seconds:null}});return true;
  }
  if(request.method==="GET"&&path==="events/"){
    send(response,200,{...(url.searchParams.get("queue")==="dead-letter"?{queue:"dead-letter"}:{}),results:[],count:0,next:null,previous:null});return true;
  }
  send(response,404,{});return true;
}
