import { test, expect } from '@playwright/test';
import { createCipheriv, createHash, randomBytes } from 'node:crypto';
import { parseIngressCapacity } from '../../src/lib/ingress-capacity';

const project='11111111-1111-1111-1111-111111111111';
const account='22222222-2222-2222-2222-222222222222';
const endpoint='33333333-3333-3333-3333-333333333333';
const source='44444444-4444-4444-4444-444444444444';
const routeId='55555555-5555-5555-5555-555555555555';
const condition={mode:'all',rules:[{path:'data.paid',op:'eq',value:true}]};

function fixtureCookie() {
  const secret=process.env.HOOKSTRIDE_SESSION_SECRET || 'replacement-dashboard-test-only-session-secret-123456789';
  const iv=randomBytes(12);
  const cipher=createCipheriv('aes-256-gcm',createHash('sha256').update(secret).digest(),iv);
  const data=JSON.stringify({version:1,token:'whrctl_fixture_not_a_real_token',expiresAt:Date.now()+1200000});
  const encrypted=Buffer.concat([cipher.update(data),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),encrypted]).toString('base64url');
}

test('mounted Production routing and source lifecycle use acknowledged server state and real transformations',async({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const writes:Record<string,unknown>[]=[];
  let active=true,sourceDeleted=false,version=1,ack=false;
  let savedRoute:Record<string,unknown>|null=null;
  let format='envelope',mapping='{}';
  const revision=()=>new Date(Date.UTC(2026,11,21,2,0,version)).toISOString();
  const pub=()=>({revision:revision(),state:ack?(active?'active':'paused'):'pending',acknowledged:ack});
  const sourceRow=()=>({id:source,name:'Fixture source',provider:'custom',routing:'rules',is_active:active,advanced_conditions:true,runtime:'go',accepted_24h:0,connected_destinations:savedRoute?1:0});
  const destination={id:endpoint,name:'Receiver',is_active:true,url:'https://receiver.example.invalid'};
  await page.route('**/api/dashboard/account?*',r=>r.fulfill({status:503,json:{detail:'Unavailable'}}));
  await page.route('**/api/dashboard/live**',r=>{
    const req=r.request(),section=new URL(req.url()).searchParams.get('section');
    if(req.method()==='POST'){
      const data=req.postDataJSON();writes.push(data);
      expect(data.project_id).toBe(project);expect(data.destination_id).toBe(endpoint);
      if(data.contract_action==='preview')return r.fulfill({json:{body:'{"order_id":"sample-123"}',bytes:25}});
      if(data.contract_action==='save'){format=data.payload_format;mapping=data.field_map_json;return r.fulfill({json:{contract:{payload_format:format,field_map_json:mapping,auth_mode:'hmac'}}});}
      return r.fulfill({status:400,json:{detail:'Unexpected mutation'}});
    }
    if(section==='delivery-contract')return r.fulfill({json:{contract:{payload_format:format,field_map_json:mapping,auth_mode:'hmac'},canSave:true,canPreview:true}});
    if(section==='sources')return r.fulfill({json:{sources:sourceDeleted?[]:[sourceRow()],routes:savedRoute?[savedRoute]:[],capabilities:{}}});
    if(section==='destinations')return r.fulfill({json:{results:[destination],count:1,hasNext:false,capabilities:{}}});
    if(section==='logs')return r.fulfill({json:{results:[],count:0}});
    if(section)return r.fulfill({json:{usage:{allowance:{effective_plan:'team',events_remaining:100}},metrics:null}});
    return r.fulfill({json:{user:{id:1,email:'fixture@example.invalid'},capabilities:{},memberships:[{account_id:account,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:project,account_id:account,account_name:'Fixture Workspace',name:'Live project',slug:'live-project',environment:'production',role:'owner',is_active:true}]}});
  });
  let inventoryReads=0;
  await page.route(url=>url.pathname==='/api/dashboard/routing',r=>{
    const req=r.request();
    if(req.method()==='GET'){
      expect(new URL(req.url()).searchParams.get('project')).toBe(project);inventoryReads++;
      return r.fulfill({json:{
      sources:sourceDeleted?[]:[sourceRow()],routes:savedRoute?[savedRoute]:[],destinations:[destination],page:1,hasNext:false,hasPrevious:false,capabilities:{create:true,edit:true,remove:true,preview:true,sourceLifecycle:true},
    }});}
    const data=req.postDataJSON();
    expect(data.project_id).toBe(project);
    if(data.action==='publication'||data.action==='source_state')return r.fulfill({json:{...pub(),is_active:active,superseded:false}});
    writes.push(data);
    if(data.action==='preview')return r.fulfill({json:{preview_only:true,basis:'published',destinations:[destination]}});
    if(data.action==='create'||data.action==='edit'){
      if(data.action==='edit')expect(data.expected_revision).toBe(revision());
      version++;ack=false;
      savedRoute={id:routeId,source,endpoint,event_pattern:data.event_pattern,conditions:data.conditions,is_active:true,source_revision:revision(),legacy_selector:false};
      return r.fulfill({status:data.action==='create'?201:202,json:{id:routeId,source,publication:pub(),route:savedRoute}});
    }
    if(data.action==='delete'){expect(data.expected_revision).toBe(revision());version++;ack=false;savedRoute=null;return r.fulfill({status:202,json:{id:routeId,source,publication:pub(),route:null}});}
    if(data.action==='source_toggle'){expect(data.source_id).toBe(source);version++;ack=false;active=data.is_active;return r.fulfill({status:202,json:{...pub(),is_active:active}});}
    if(data.action==='source_delete'){expect(active).toBe(false);expect(ack).toBe(true);sourceDeleted=true;return r.fulfill({json:{id:source,deleted:true}});}
    return r.fulfill({status:400,json:{detail:'Unexpected action'}});
  });
  await page.goto('/dashboard');
  const nav=page.locator('nav');
  await nav.getByRole('button',{name:/^Projects/}).click();
  await expect(page.getByRole('heading',{name:'Live project',exact:true})).toBeVisible();
  await nav.getByRole('button',{name:/Routing & Transforms/}).click();
  await expect.poll(()=>inventoryReads,{message:'Mounted route panel must request authoritative project inventory'}).toBeGreaterThan(0);
  const add=page.getByRole('button',{name:'Add Connection',exact:true});
  await expect(add).toBeEnabled();
  await add.click();
  const form=page.getByRole('dialog',{name:'Create Connection'});
  await form.getByLabel('Event Filter').fill('order.*');
  await form.getByText('Advanced conditions',{exact:true}).click();
  await form.getByLabel('Payload conditions (JSON)').fill(JSON.stringify(condition));
  await form.getByRole('button',{name:'Save Connection'}).click();
  await expect(page.getByText('Saved. Waiting for the delivery runtime to acknowledge this exact revision.',{exact:true})).toBeVisible();
  ack=true;
  await expect(page.getByText('Saved routing configuration acknowledged by the delivery runtime.',{exact:true})).toBeVisible({timeout:10000});
  await page.getByRole('button',{name:'Edit connection order.*'}).click();
  const edit=page.getByRole('dialog',{name:'Edit Connection'});
  await edit.getByLabel('Event Filter').fill('invoice.*');
  await edit.getByRole('button',{name:'Save Connection'}).click();
  await expect(page.getByRole('button',{name:'Edit connection invoice.*'})).toBeVisible();
  ack=true;
  await page.getByLabel('Routing source').selectOption(source);
  await page.getByLabel('Routing event type').fill('invoice.created');
  await page.getByLabel('Routing payload (JSON)').fill('{"data":{"paid":true}}');
  await page.getByRole('button',{name:'Preview Routes'}).click();
  await expect(page.getByText('Receiver · Matched')).toBeVisible();
  await page.getByRole('button',{name:'Configure Receiver'}).click();
  const contract=page.getByRole('dialog',{name:'Delivery Format'});
  await contract.getByLabel('Payload Format').selectOption('mapped');
  await contract.getByLabel('Field Map JSON').fill('{"order_id":"payload.order.id"}');
  await contract.getByRole('button',{name:'Preview Payload'}).click();
  await expect(contract.getByTestId('delivery-preview')).toHaveText('{"order_id":"sample-123"}');
  await contract.getByRole('button',{name:'Save Delivery Format'}).click();
  await expect(contract.getByText('Delivery format saved.')).toBeVisible();
  await contract.getByRole('button',{name:'Close',exact:true}).click();
  await page.getByRole('button',{name:'Delete connection invoice.*'}).click();
  await page.getByRole('dialog',{name:'Delete Connection'}).getByRole('button',{name:'Confirm Deletion'}).click();
  await expect(page.getByText('No connections configured.',{exact:true})).toBeVisible();
  await nav.getByRole('button',{name:/Inbound Sources/}).click();
  const row=page.getByRole('table').filter({has:page.getByRole('columnheader',{name:'Source & Provider',exact:true})}).locator('tbody tr').filter({hasText:'Fixture source'});
  await expect(row.getByRole('button',{name:'Pause',exact:true})).toBeEnabled();
  await row.getByRole('button',{name:'Pause',exact:true}).click();
  await expect(page.getByTestId('source-lifecycle-notice')).toContainText('Saved. Waiting for the exact source revision to be acknowledged.');
  await expect(row.getByRole('button',{name:'Delete source Fixture source'})).toBeDisabled();
  ack=true;
  await expect(row.getByRole('button',{name:'Resume',exact:true})).toBeEnabled({timeout:10000});
  await row.getByRole('button',{name:'Resume',exact:true}).click();
  await expect(page.getByTestId('source-lifecycle-notice')).toContainText('Saved. Waiting for the exact source revision to be acknowledged.');
  ack=true;
  await expect(row.getByRole('button',{name:'Pause',exact:true})).toBeEnabled({timeout:10000});
  await row.getByRole('button',{name:'Pause',exact:true}).click();
  await expect(page.getByTestId('source-lifecycle-notice')).toContainText('Saved. Waiting for the exact source revision to be acknowledged.');
  ack=true;
  await expect(row.getByRole('button',{name:'Delete source Fixture source'})).toBeEnabled({timeout:10000});
  await row.getByRole('button',{name:'Delete source Fixture source'}).click();
  await page.getByRole('dialog',{name:'Delete source'}).getByRole('button',{name:'Confirm Deletion'}).click();
  await expect(row).toHaveCount(0);
  expect(writes.map(w=>w.action??w.contract_action)).toEqual(['create','edit','preview','preview','save','delete','source_toggle','source_toggle','source_toggle','source_delete']);
  expect(writes[0].conditions).toEqual(condition);
  expect(await page.evaluate(()=>Object.keys(localStorage).filter(k=>k.startsWith('hookstride.dashboard.preview.v2:Production:')))).toEqual([]);
});

test('confirmed Free Production plan shows real upgrade notices while preserving basic routing and envelope rollback',async({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  let writes=0;
  const destination={id:endpoint,name:'Receiver',is_active:true,url:'https://receiver.example.invalid'};
  const sourceRow={id:source,name:'Fixture source',provider:'custom',routing:'rules',is_active:true,advanced_conditions:false,runtime:'go'};
  await page.route('**/api/dashboard/account?*',r=>r.fulfill({status:503,json:{detail:'Unavailable'}}));
  await page.route('**/api/dashboard/live**',r=>{
    const req=r.request(),section=new URL(req.url()).searchParams.get('section');
    if(req.method()==='POST'){writes++;return r.fulfill({status:400,json:{detail:'Unexpected mutation'}});}
    if(section==='delivery-contract')return r.fulfill({json:{contract:{payload_format:'mapped',field_map_json:'{"order_id":"payload.order.id"}',auth_mode:'signed'},canSave:true,canPreview:true}});
    if(section==='sources')return r.fulfill({json:{sources:[sourceRow],routes:[],capabilities:{}}});
    if(section==='destinations')return r.fulfill({json:{results:[destination],count:1,hasNext:false,capabilities:{}}});
    if(section==='logs')return r.fulfill({json:{results:[],count:0}});
    if(section)return r.fulfill({json:{usage:{allowance:{effective_plan:'free',events_remaining:100}},metrics:null}});
    return r.fulfill({json:{user:{id:1,email:'fixture@example.invalid'},capabilities:{},memberships:[{account_id:account,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:project,account_id:account,account_name:'Fixture Workspace',name:'Live project',slug:'live-project',environment:'production',role:'owner',is_active:true,workspace_plan_features:{version:1,plan:'free',included:{advanced_routing:false,payload_transformations:false}}}]}});
  });
  await page.route(url=>url.pathname==='/api/dashboard/routing',r=>{
    if(r.request().method()!=='GET'){writes++;return r.fulfill({status:400,json:{detail:'Unexpected mutation'}});}
    return r.fulfill({json:{sources:[sourceRow],routes:[],destinations:[destination],page:1,hasNext:false,hasPrevious:false,capabilities:{create:true,edit:true,remove:true,preview:true}}});
  });
  await page.goto('/dashboard?mode=production');
  const nav=page.locator('nav');
  await nav.getByRole('button',{name:/^Projects/}).click();
  await expect(page.getByRole('heading',{name:'Live project',exact:true})).toBeVisible();
  await nav.getByRole('button',{name:/Routing & Transforms/}).click();
  await page.getByRole('button',{name:'Add Connection',exact:true}).click();
  const form=page.getByRole('dialog',{name:'Create Connection'});
  await form.getByText('Advanced conditions',{exact:true}).click();
  await expect(form.locator('[data-plan-upgrade="advanced_routing"]')).toContainText('Requires Flex or Team');
  await expect(form.getByLabel('Payload conditions (JSON)')).toBeDisabled();
  await expect(form.getByLabel('Event Filter')).toBeEnabled();
  await expect(form.getByRole('button',{name:'Save Connection'})).toBeEnabled();
  await form.getByRole('button',{name:'Cancel',exact:true}).click();
  await page.getByRole('button',{name:'Configure Receiver'}).click();
  const contract=page.getByRole('dialog',{name:'Delivery Format'});
  await expect(contract.locator('[data-plan-upgrade="payload_transformations"]')).toContainText('Requires Flex or Team');
  await expect(contract.getByRole('option',{name:'Mapped JSON fields'})).toHaveAttribute('disabled','');
  await expect(contract.getByRole('option',{name:'Raw JSON payload'})).toHaveAttribute('disabled','');
  await expect(contract.getByRole('button',{name:'Save Delivery Format'})).toBeDisabled();
  await expect(contract.getByRole('button',{name:'Preview Payload'})).toBeDisabled();
  await contract.getByLabel('Payload Format').selectOption('envelope');
  await expect(contract.getByRole('button',{name:'Save Delivery Format'})).toBeEnabled();
  await expect(contract.getByRole('button',{name:'Preview Payload'})).toBeEnabled();
  expect(writes).toBe(0);
});


test("unlimited source count requires an explicit authoritative marker",()=>{
  expect(parseIngressCapacity({active:105,limit:null,unlimited:true})).toEqual({active:105,limit:null,unlimited:true});
  expect(parseIngressCapacity({active:105,limit:null})).toBeNull();
  expect(parseIngressCapacity({active:105,limit:15,unlimited:true})).toBeNull();
  expect(parseIngressCapacity({active:5,limit:5})).toEqual({active:5,limit:5});
});

test("paused source can prepare an unfiltered default path without being activated",async({page,context})=>{
  await context.addCookies([{name:"hookstride_web_session",value:fixtureCookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  const paused={id:source,name:"Paused provider account",provider:"custom",routing:"rules",is_active:false,advanced_conditions:true,runtime:"go",accepted_24h:0,connected_destinations:0};
  const destination={id:endpoint,name:"Shared receiver",is_active:true,url:"https://receiver.invalid"};
  const revision=new Date().toISOString();
  let saved:Record<string,unknown>|null=null;
  const writes:Record<string,unknown>[]=[];
  await page.route("**/api/dashboard/account?*",r=>r.fulfill({status:503,json:{detail:"Unavailable"}}));
  await page.route("**/api/dashboard/live**",r=>{
    const section=new URL(r.request().url()).searchParams.get("section");
    if(section==="sources")return r.fulfill({json:{sources:[paused],routes:saved?[saved]:[],capabilities:{}}});
    if(section==="destinations")return r.fulfill({json:{results:[destination],count:1,hasNext:false,capabilities:{}}});
    if(section==="logs")return r.fulfill({json:{results:[],count:0}});
    if(section)return r.fulfill({json:{usage:{allowance:{effective_plan:"free",events_remaining:100}},metrics:null}});
    return r.fulfill({json:{user:{id:1,email:"fixture@example.invalid"},capabilities:{},memberships:[{account_id:account,account_name:"Fixture Workspace",role:"owner"}],projects:[{id:project,account_id:account,account_name:"Fixture Workspace",name:"Live project",slug:"live-project",environment:"production",role:"owner",is_active:true}]}});
  });
  await page.route(url=>url.pathname==="/api/dashboard/routing",r=>{
    if(r.request().method()==="GET")return r.fulfill({json:{sources:[paused],routes:saved?[saved]:[],destinations:[destination],defaultForwarding:true,page:1,hasNext:false,hasPrevious:false,capabilities:{create:true,edit:true,remove:true,preview:false,sourceLifecycle:true}}});
    const data=r.request().postDataJSON();writes.push(data);
    expect(data).toMatchObject({action:"create",project_id:project,source_id:source,destination_id:endpoint,event_pattern:"*",conditions:{},source_default:true});
    saved={id:routeId,source,endpoint,event_pattern:"*",conditions:{},is_active:true,is_source_default:true,source_revision:revision,legacy_selector:false};
    return r.fulfill({status:201,json:{id:routeId,source,route:saved,publication:{revision,state:"paused",acknowledged:true}}});
  });
  await page.goto("/dashboard");
  const nav=page.locator("nav");
  await nav.getByRole("button",{name:/^Projects/}).click();
  await expect(page.getByRole("heading",{name:"Live project",exact:true})).toBeVisible();
  await nav.getByRole("button",{name:/Routing & Transforms/}).click();
  const add=page.getByRole("button",{name:"Add Connection",exact:true});
  await expect(add).toBeEnabled();
  await add.click();
  const form=page.getByRole("dialog",{name:"Create Connection"});
  await expect(form.getByText(/Activate this source in Inbound Sources after saving/)).toBeVisible();
  await expect(form.getByLabel("Event Filter")).toBeDisabled();
  await form.getByRole("button",{name:"Save Connection"}).click();
  await expect(page.getByText("Default forwarding",{exact:true})).toBeVisible();
  await expect(add).toBeDisabled();
  expect(writes).toHaveLength(1);
});


test("large live source inventory uses existing source page controls instead of full inventory reads",async({page,context})=>{
  await context.addCookies([{name:"hookstride_web_session",value:fixtureCookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  const reads:number[]=[];
  await page.route("**/api/dashboard/account?*",r=>r.fulfill({status:503,json:{detail:"Unavailable"}}));
  await page.route("**/api/dashboard/live**",r=>{
    const params=new URL(r.request().url()).searchParams,section=params.get("section");
    if(section==="sources"){
      const current=Number(params.get("sourcePage")??1),limit=Number(params.get("sourceLimit"));
      expect(limit).toBe(12);reads.push(current);
      const rows=Array.from({length:12},(_,index)=>{
        const value=(current-1)*12+index+1;
        return {id:"60000000-0000-0000-0000-"+String(value).padStart(12,"0"),
          name:"Connected account "+value,provider:"custom",routing:"rules",is_active:true,
          advanced_conditions:true,runtime:"go",connected_destinations:1,accepted_24h:2};
      });
      return r.fulfill({json:{sources:rows,routes:[],capabilities:{createSource:true,renameSource:true},
        sourcePagination:{page:current,limit,count:1025,providerCounts:{custom:1025},sortApplied:"name"}}});
    }
    if(section==="destinations")return r.fulfill({json:{results:[],count:0,hasNext:false,capabilities:{}}});
    if(section==="logs")return r.fulfill({json:{results:[],count:0}});
    if(section)return r.fulfill({json:{usage:{allowance:{effective_plan:"free",events_remaining:100}},metrics:null,allowance:{effective_plan:"free",events_remaining:100}}});
    return r.fulfill({json:{user:{id:1,email:"fixture@example.invalid"},capabilities:{},memberships:[{account_id:account,account_name:"Fixture Workspace",role:"owner"}],projects:[{id:project,account_id:account,account_name:"Fixture Workspace",name:"Live project",slug:"live-project",environment:"production",role:"owner",is_active:true}]}});
  });
  await page.goto("/dashboard");
  const nav=page.locator("nav");
  await nav.getByRole("button",{name:/^Projects/}).click();
  await expect(page.getByRole("heading",{name:"Live project",exact:true})).toBeVisible();
  await nav.getByRole("button",{name:/Inbound Sources/}).click();
  await expect(page.getByText("Connected account 1",{exact:true})).toBeVisible();
  await expect(page.getByText("Page 1 / 86",{exact:true})).toBeVisible();
  await page.getByRole("button",{name:"Next",exact:true}).click();
  await expect(page.getByText("Connected account 13",{exact:true})).toBeVisible();
  await expect(page.getByText("Page 2 / 86",{exact:true})).toBeVisible();
  await expect(page.getByText("Connected account 1",{exact:true})).toHaveCount(0);
  expect(reads).toContain(2);
});
