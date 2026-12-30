import { test, expect } from '@playwright/test';
import { createCipheriv, createHash, randomBytes } from 'node:crypto';
import { parseDashboardRecoverySettings, dashboardRecoveryDisplay } from '../../src/lib/project-recovery';

const projectId='11111111-1111-1111-1111-111111111111';
const workspaceId='22222222-2222-2222-2222-222222222222';
const receiver='33333333-3333-3333-3333-333333333333';
const paused='44444444-4444-4444-4444-444444444444';
const optedOut='66666666-6666-4666-8666-666666666666';
const missing='55555555-5555-5555-5555-555555555555';
const policy={
  included:true, available:true, default_enabled:true, window_hours:24, max_replays_per_event:1,
  trigger:'successful_delivery', eligible_failure:'receiver_http_5xx',
  destinations:[
    {id:receiver,name:'Live recovery receiver',active:true,enabled:true,effective:true},
    {id:paused,name:'Paused recovery receiver',active:false,enabled:true,effective:false},
  ],
};

test('current recovery contract distinguishes saved and effective policy',()=>{
  const parsed=parseDashboardRecoverySettings({...policy,extra:'not forwarded'});
  expect(parsed).toEqual({...policy,configurable:false,plan_max_replays_per_event:1,available_triggers:[],
    destinations:policy.destinations.map(row=>({...row,trigger:"successful_delivery",max_replays_per_event:1}))});
  expect(parseDashboardRecoverySettings(JSON.parse(JSON.stringify(parsed)))).toEqual(parsed);
  expect(dashboardRecoveryDisplay(parsed,receiver,true,true,true)).toMatchObject({
    enabled:true,effective:true,mode:'on-recovery',maxAttempts:1,windowHours:24,status:'Auto-Replay ON',
  });
  expect(dashboardRecoveryDisplay(parsed,paused,false,true,true).status).toBe('Auto-Replay Paused');
  expect(dashboardRecoveryDisplay(parsed,receiver,true,true,false).effective).toBe(false);
  expect(dashboardRecoveryDisplay(parsed,receiver,true,false,true).effective).toBe(false);
  expect(dashboardRecoveryDisplay(parsed,missing,true,true,true).status).toBe('Auto-Replay Unavailable');
  expect(dashboardRecoveryDisplay(null,receiver,true,true,true).policyKnown).toBe(false);
  expect(parseDashboardRecoverySettings({...policy,trigger:'scheduled'})).toBeNull();
  expect(parseDashboardRecoverySettings({...policy,available:false})).toBeNull();
  expect(parseDashboardRecoverySettings({...policy,destinations:[policy.destinations[0],policy.destinations[0]]})).toBeNull();
  expect(parseDashboardRecoverySettings({...policy,destinations:[{...policy.destinations[0],id:'bad'}]})).toBeNull();
  const free=parseDashboardRecoverySettings({...policy,included:false,available:false,default_enabled:false,
    destinations:[{...policy.destinations[0],effective:false}]});
  expect(dashboardRecoveryDisplay(free,receiver,true,false,false)).toMatchObject({enabled:false,effective:false,status:'Manual Only',maxAttempts:''});
  expect(parseDashboardRecoverySettings(JSON.parse(JSON.stringify(free)))).toEqual(free);
});

test('verified runtime limits and exact destination projections control editable policies',()=>{
  const expanded={...policy,window_hours:48,configurable:true,plan_max_replays_per_event:10,
    available_triggers:["successful_delivery","scheduled_sweeps"],
    destinations:policy.destinations.map(item=>({...item,trigger:"scheduled_sweeps",max_replays_per_event:10}))};
  const parsed=parseDashboardRecoverySettings(expanded);
  expect(dashboardRecoveryDisplay(parsed,receiver,true,true,true)).toMatchObject({
    configurable:true,mode:"scheduled",maxAttempts:10,planMaxAttempts:10,
    availableModes:["on-recovery","scheduled"],effective:true,
  });
  expect(parseDashboardRecoverySettings({...expanded,plan_max_replays_per_event:3})).toBeNull();
  expect(parseDashboardRecoverySettings({...expanded,destinations:[{...expanded.destinations[0],max_replays_per_event:11}]})).toBeNull();
  expect(dashboardRecoveryDisplay(parsed,receiver,true,true,false).configurable).toBe(false);
  const pending={...expanded,destinations:[{...expanded.destinations[0],effective:false}]};
  expect(dashboardRecoveryDisplay(parseDashboardRecoverySettings(pending),receiver,true,true,true)).toMatchObject({
    configurable:true,effective:false,status:"Auto-Replay Unavailable",
  });
  const flex={...expanded,plan_max_replays_per_event:3,available_triggers:["successful_delivery"],
    destinations:[{...expanded.destinations[0],effective:false}]};
  expect(dashboardRecoveryDisplay(parseDashboardRecoverySettings(flex),receiver,true,true,true)).toMatchObject({
    configurable:true,planMaxAttempts:3,availableModes:["on-recovery"],effective:false,
  });
});

function fixtureCookie() {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || 'replacement-dashboard-test-only-session-secret-123456789';
  const iv = randomBytes(12);
  const cipher = createCipheriv('aes-256-gcm', createHash('sha256').update(secret).digest(), iv);
  const payload = JSON.stringify({version:1,token:'whrctl_fixture_not_a_real_token',expiresAt:Date.now()+60_000*30});
  const encrypted = Buffer.concat([cipher.update(payload, 'utf8'), cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),encrypted]).toString('base64url');
}

test('Production displays server recovery settings without enabling preview sweeps or replay caps',async({page,context,request})=>{
  const unauth=await request.get('/api/dashboard/live?section=recovery-settings&project='+projectId);
  expect(unauth.status()).toBe(401);
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  await page.route('**/api/dashboard/account?*',route=>route.fulfill({status:503,json:{detail:'Unavailable'}}));
  const requests:string[]=[];
  await page.route('**/api/dashboard/live**',async route=>{
    const q=new URL(route.request().url()).searchParams;
    const section=q.get('section');
    if(section==='recovery-settings'){
      requests.push(q.get('project')||'');
      return route.fulfill({json:{project:projectId,policy:parseDashboardRecoverySettings({...policy,
        destinations:[...policy.destinations,{id:optedOut,name:'Manual receiver',active:true,enabled:false,effective:false}],
      })}});
    }
    if(section==='destinations')return route.fulfill({json:{results:[
      {id:receiver,name:'Live recovery receiver',url:'https://receiver.example.invalid',is_active:true,auto_replay_available:true,auto_replay_enabled:true},
      {id:paused,name:'Paused recovery receiver',url:'https://paused.example.invalid',is_active:false,auto_replay_available:true,auto_replay_enabled:true},
      {id:optedOut,name:'Manual receiver',url:'https://manual.example.invalid',is_active:true,auto_replay_available:true,auto_replay_enabled:false},
      {id:missing,name:'Unknown recovery receiver',url:'https://unknown.example.invalid',is_active:true,auto_replay_available:true,auto_replay_enabled:true},
    ],count:4,hasNext:false,capabilities:{edit:true}}});
    if(section==='sources')return route.fulfill({json:{sources:[],routes:[],capabilities:{}}});
    if(section==='logs')return route.fulfill({json:{results:[],count:0}});
    if(section)return route.fulfill({json:{usage:{allowance:{effective_plan:'team',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:"70ab5928-40d4-4d30-8f20-9f75851fc912",public_id:"70ab5928-40d4-4d30-8f20-9f75851fc912",email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},capabilities:{create:true,deletion:true},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Project',slug:'project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard?mode=production&section=overview');
  await expect(page.getByRole('row').filter({hasText:'Live recovery receiver'})).toContainText('Auto-Replay ON');
  await expect(page.getByRole('row').filter({hasText:'Paused recovery receiver'})).toContainText('Auto-Replay Paused');
  await expect(page.getByRole('row').filter({hasText:'Manual receiver'})).toContainText('Manual Only');
  await expect(page.getByRole('row').filter({hasText:'Unknown recovery receiver'})).toContainText('Auto-Replay Unavailable');
  await page.locator('nav').getByRole('button',{name:/^Destinations/}).click();
  await expect(page.getByText('Eligible HTTP 5xx failures • 24h recovery window',{exact:true})).toBeVisible();
  await expect(page.getByRole('option',{name:'Cap: 1 replay',exact:true})).toHaveCount(3);
  await expect(page.getByRole('option',{name:'Trigger: Successful Delivery',exact:true})).toHaveCount(3);
  await expect(page.getByRole('option',{name:'Trigger: Scheduled Backoff Sweeps',exact:true})).toHaveCount(0);
  await expect(page.getByRole('option',{name:'Cap: 10 replays',exact:true})).toHaveCount(0);
  await page.locator('nav').getByRole('button',{name:/^DLQ & Auto-Replay/}).click();
  await expect(page.getByText('Confirmed Auto-Replay Active on 1/4 Destinations',{exact:true})).toBeVisible();
  expect(requests).toEqual([projectId]);
  await page.locator('aside').getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByText('Confirmed Auto-Replay Active on 1/4 Destinations',{exact:true})).toHaveCount(0);
  expect(requests).toEqual([projectId]);
});

test('verified Flex runtime saves an explicit trigger and cap pair, without claiming effective recovery',async({page,context,request})=>{
  const unauth=await request.post('/api/dashboard/live',{data:{
    recovery_action:"configure",project_id:projectId,destination_id:receiver,
    trigger:"successful_delivery",max_replays_per_event:3,
  },headers:{origin:"https://127.0.0.1:3213"}});
  expect(unauth.status()).toBe(401);
  const crossOrigin=await request.post('/api/dashboard/live',{data:{recovery_action:"configure"},
    headers:{origin:"https://unrelated.example"}});
  expect(crossOrigin.status()).toBe(403);
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  await page.route('**/api/dashboard/account?*',route=>route.fulfill({status:503,json:{detail:'Unavailable'}}));
  let livePolicy={...policy,window_hours:48,configurable:true,plan_max_replays_per_event:3,
    available_triggers:['successful_delivery'],
    destinations:[{...policy.destinations[0],effective:false,trigger:'scheduled_sweeps',max_replays_per_event:10}]};
  let reads=0;
  let release!:()=>void;
  const saving=new Promise<void>(resolve=>{release=resolve;});
  const writes:unknown[]=[];
  await page.route('**/api/dashboard/live**',async route=>{
    if(route.request().method()==='POST'){
      const body=route.request().postDataJSON();
      writes.push(body);
      if (body.destination_action === 'auto_replay') {
        expect(body.destination_id).toBe(receiver);
        const enabled=body.auto_replay_enabled;
        if(enabled) await saving;
        livePolicy={...livePolicy,destinations:[{...livePolicy.destinations[0],enabled,effective:false}]};
        return route.fulfill({json:{destination:{id:receiver,auto_replay_available:true,auto_replay_enabled:enabled}}});
      }
      expect(body).toEqual({recovery_action:'configure',project_id:projectId,destination_id:receiver,
        trigger:'successful_delivery',max_replays_per_event:3});
      livePolicy={...livePolicy,destinations:[{...livePolicy.destinations[0],trigger:'successful_delivery',max_replays_per_event:3}]};
      return route.fulfill({json:{project:projectId,policy:livePolicy}});
    }
    const section=new URL(route.request().url()).searchParams.get('section');
    if(section==='recovery-settings') return route.fulfill({json:{project:projectId,policy:livePolicy}});
    if(section==='destinations') reads++;
    if(section==='destinations') return route.fulfill({json:{results:[
      {id:receiver,name:'Live recovery receiver',url:'https://receiver.example.invalid',is_active:true,auto_replay_available:true,auto_replay_enabled:true},
    ],count:1,hasNext:false,capabilities:{edit:true}}});
    if(section==='sources') return route.fulfill({json:{sources:[],routes:[],capabilities:{}}});
    if(section==='logs') return route.fulfill({json:{results:[],count:0}});
    if(section) return route.fulfill({json:{usage:{allowance:{effective_plan:'flex',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:"70ab5928-40d4-4d30-8f20-9f75851fc912",public_id:"70ab5928-40d4-4d30-8f20-9f75851fc912",email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},capabilities:{create:true,deletion:true},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Project',slug:'project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard?mode=production&section=overview');
  await page.locator('nav').getByRole('button',{name:/^Destinations/}).click();
  const trigger=page.getByLabel('Auto-Replay trigger');
  const cap=page.getByLabel('Auto-Replay cap');
  await expect(trigger).toHaveValue('scheduled');
  await expect(cap).toHaveValue('10');
  await trigger.selectOption('on-recovery');
  await expect(page.getByText('Unsaved policy: choose a permitted trigger and cap.')).toBeVisible();
  expect(writes).toHaveLength(0);
  await cap.selectOption('3');
  await expect.poll(()=>writes.length).toBe(1);
  await expect(trigger).toHaveValue('on-recovery');
  await expect(cap).toHaveValue('3');
  await expect(page.getByText('Auto-Replay pending',{exact:true}).first()).toBeVisible();
  await page.getByRole('button',{name:'Auto-Replay: Enabled'}).click();
  await page.getByRole('button',{name:'Auto-Replay: Off (Opt-in)'}).click();
  await expect(page.getByRole('button',{name:'Auto-Replay: Saving…'})).toBeDisabled();
  release();
  await expect(page.getByText('Auto-Replay pending',{exact:true}).first()).toBeVisible();
  await expect(page.getByText('Auto-Replay Unavailable',{exact:true})).toHaveCount(0);
  livePolicy={...livePolicy,destinations:[{...livePolicy.destinations[0],effective:true}]};
  await expect(page.getByText(/Eligible HTTP 5xx failures • 48h/)).toBeVisible({timeout:10000});
  expect(reads).toBe(1);
  expect(writes).toHaveLength(3);
  await expect(page.getByText('Unsaved policy: choose a permitted trigger and cap.')).toHaveCount(0);
});

const registrationSite = "https://127.0.0.1:3215";
function registrationCookie(scenario:string) {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || 'replacement-dashboard-test-only-session-secret-123456789';
  const iv = randomBytes(12);
  const cipher = createCipheriv('aes-256-gcm', createHash('sha256').update(secret).digest(), iv);
  const encrypted = Buffer.concat([cipher.update(JSON.stringify({version:1,
    token:`whrctl_registration_replay_${scenario}_${randomBytes(8).toString("hex")}`,expiresAt:Date.now()+1_800_000})),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),encrypted]).toString('base64url');
}
for (const scenario of ["team","flex","inherit"]) test(`registration saves ${scenario} outage choice in one actual signed BFF create`,async({browser})=>{
  const context=await browser.newContext({ignoreHTTPSErrors:true,viewport:{width:scenario==="flex"?390:1366,height:800}});
  try {
    await context.addCookies([{name:"hookstride_web_session",value:registrationCookie(scenario),url:registrationSite,httpOnly:true}]);
    await context.grantPermissions(["clipboard-read","clipboard-write"],{origin:registrationSite});
    const page=await context.newPage();
    const writes:unknown[]=[];
    page.on("request",request=>{
      if(request.method()==="POST" && new URL(request.url()).pathname==="/api/dashboard/live")writes.push(request.postDataJSON());
    });
    await page.goto(registrationSite+"/dashboard?mode=production&section=destinations");
    await expect(page).toHaveURL(/\/dashboard\?mode=production&section=destinations/);
    await expect(page.locator(".hs-dashboard main")).toBeVisible();
    await page.getByRole("button",{name:"Register Destination",exact:true}).click();
    const dialog=page.getByRole("dialog",{name:"Register Outbound Destination"});
    const toggle=dialog.getByRole("button",{name:"Enable automatic outage replay"});
    await expect(toggle).toHaveAttribute("aria-pressed","true");
    await expect(dialog).not.toContainText("Plan default");
    await expect(dialog).not.toContainText("adjust after registration");
    const trigger=dialog.getByLabel("Recovery trigger");
    const cap=dialog.getByLabel("Maximum replays per event");
    await expect(trigger.locator("option")).toHaveCount(scenario==="flex"?1:2);
    await expect(cap.locator("option")).toHaveCount(scenario==="flex"?3:10);
    if(scenario==="team"){
      await expect(dialog).toContainText("Best for steady traffic");
      await trigger.selectOption("scheduled_sweeps");
      await expect(dialog).toContainText("Best for occasional traffic");
      await cap.selectOption("7");
    }else if(scenario==="flex"){
      await toggle.click();
      await expect(toggle).toHaveAttribute("aria-pressed","false");
      await expect(trigger).toHaveCount(0);
    }
    await dialog.getByLabel("Destination Name").fill("Registration fixture");
    await dialog.getByLabel("HTTPS Receiver URL").fill("https://receiver.example.invalid/hook");
    await dialog.getByRole("button",{name:"Create Destination"}).click();
    await expect(dialog).toHaveCount(0);
    await expect(page.getByRole("heading",{name:"Registration fixture",exact:true})).toBeVisible();
    const destinationId=page.getByTestId("destination-id");
    const url=page.getByText("https://receiver.example.invalid/hook",{exact:true});
    await expect(destinationId).toHaveText("33333333-3333-4333-8333-333333333333");
    const idRow=destinationId.locator("..");
    const [urlBox,idBox]=await Promise.all([url.boundingBox(),idRow.boundingBox()]);
    expect(urlBox).not.toBeNull();expect(idBox).not.toBeNull();
    expect(idBox!.y).toBeGreaterThanOrEqual(urlBox!.y+urlBox!.height);
    expect(idBox!.x+idBox!.width).toBeLessThanOrEqual(scenario==="flex"?390:1366);
    await page.getByRole("button",{name:"Copy destination ID for Registration fixture"}).click();
    await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe("33333333-3333-4333-8333-333333333333");
    await expect(page.getByText("Destination ID copied",{exact:true})).toBeAttached();
    expect(writes).toEqual([{destination_action:"create",project_id:projectId,name:"Registration fixture",url:"https://receiver.example.invalid/hook",
      ...(scenario==="team"?{auto_replay_enabled:true,auto_replay_trigger:"scheduled_sweeps",auto_replay_max_replays:7}
        :scenario==="flex"?{auto_replay_enabled:false}:{})}]);
    const receipt=await page.evaluate(async project=>{const res=await fetch("/api/dashboard/live?section=recovery-settings&project="+project);return res.json();},projectId);
    expect(receipt.policy.destinations).toHaveLength(1);
    expect(receipt.policy.destinations[0]).toMatchObject({enabled:scenario!=="flex",effective:false,
      trigger:scenario==="team"?"scheduled_sweeps":"successful_delivery",max_replays_per_event:scenario==="team"?7:1});
  } finally {await context.close();}
});

for(const scenario of ["flex","free","unavailable","viewer"])test(`registration rejects forbidden ${scenario} outage policy before forwarding`,async({browser})=>{
  const context=await browser.newContext({ignoreHTTPSErrors:true});
  try{
    await context.addCookies([{name:"hookstride_web_session",value:registrationCookie(scenario),url:registrationSite,httpOnly:true}]);
    const page=await context.newPage();await page.goto(registrationSite+"/dashboard?mode=production&section=destinations");
    await expect(page).toHaveURL(/\/dashboard\?mode=production&section=destinations/);
    await expect(page.locator(".hs-dashboard main")).toBeVisible();
    if(scenario==="free"||scenario==="unavailable"){
      await page.getByRole("button",{name:"Register Destination",exact:true}).click();
      const dialog=page.getByRole("dialog",{name:"Register Outbound Destination"});
      await expect(dialog.getByRole("button",{name:"Enable automatic outage replay"})).toHaveCount(0);
      await expect(dialog.getByLabel("Recovery trigger")).toHaveCount(0);
      await expect(dialog.getByRole("button",{name:"Create Destination"})).toBeEnabled();
      await dialog.getByRole("button",{name:"Cancel"}).click();
    }
    const body={destination_action:"create",project_id:projectId,name:"Registration fixture",url:"https://receiver.example.invalid/hook",
      auto_replay_enabled:true,auto_replay_trigger:"scheduled_sweeps",auto_replay_max_replays:10};
    const result=await page.evaluate(async body=>{const r=await fetch("/api/dashboard/live",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});return r.status;},body);
    expect(result).toBe(scenario==="flex"?400:scenario==="viewer"?403:409);
    const polling=await page.evaluate(async body=>{const r=await fetch("/api/dashboard/live",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({...body,transport:"polling"})});return r.status;},body);
    expect(polling).toBe(400);
    const inventory=await page.evaluate(async project=>{const r=await fetch("/api/dashboard/live?section=destinations&project="+project);return r.json();},projectId);
    expect(inventory.results).toHaveLength(0);
  }finally{await context.close();}
});
