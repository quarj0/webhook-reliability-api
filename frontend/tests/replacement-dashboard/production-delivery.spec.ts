import { test, expect } from '@playwright/test';
import { createCipheriv, createHash, randomBytes } from 'node:crypto';


const workspaceId = '22222222-2222-2222-2222-222222222222';
const projectId = '11111111-1111-1111-1111-111111111111';
function fixtureCookie(token = 'whrctl_fixture_not_a_real_token', expiresAt = Date.now()+60_000*30) {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET || 'replacement-dashboard-test-only-session-secret-123456789';
  const iv = randomBytes(12);
  const cipher = createCipheriv('aes-256-gcm', createHash('sha256').update(secret).digest(), iv);
  const payload = JSON.stringify({version:1,token,expiresAt});
  const encrypted = Buffer.concat([cipher.update(payload, 'utf8'), cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),encrypted]).toString('base64url');
}

test('live destination controls persist only accepted backend changes and display secrets only after explicit authorized actions', async ({page,context})=>{
  await context.grantPermissions(['clipboard-read','clipboard-write'],{origin:'http://127.0.0.1:3213'});
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const destinationId='55555555-5555-5555-5555-555555555555';
  const secret='whsec_' + Buffer.alloc(32,9).toString('base64');
  const rotated='whsec_' + Buffer.alloc(32,8).toString('base64');
  let items: Record<string,unknown>[]=[];
  let currentSecret=secret, revision='2026-01-01T00:00:00Z';
  let protectedDelete=true;
  await page.route('**/api/dashboard/delivery-stream**',route=>route.fulfill({status:204}));
  const writes: Record<string,unknown>[]=[];
  await page.route('**/api/dashboard/live**',async route=>{
    const req=route.request();
    const url=new URL(req.url());
    if(req.method()==='POST'){
      const body=req.postDataJSON();
      writes.push(body);
      switch(body.destination_action){
        case 'create':
          items=[{id:destinationId,transport:"http",name:body.name,url:body.url,is_active:true,signing_protocol:body.signing_protocol,auto_replay_available:true,auto_replay_enabled:false,updated_at:revision}];
          return route.fulfill({status:201,json:{destination:items[0],signing_secret:secret}});
        case 'edit':
          revision='2026-01-01T00:00:01Z';
          items=[{...items[0],name:body.name,url:body.url,updated_at:revision}];
          return route.fulfill({json:{destination:items[0]}});
        case 'status':
          items=[{...items[0],is_active:body.is_active}];
          return route.fulfill({json:{destination:items[0]}});
        case 'auto_replay':
          items=[{...items[0],auto_replay_enabled:body.auto_replay_enabled}];
          return route.fulfill({json:{destination:items[0]}});
        case 'reveal':
          return route.fulfill({json:{id:destinationId,signing_secret:currentSecret}});
        case 'rotate':
          expect(body.confirm).toBe(true);
          expect(body.expected_updated_at).toBe(revision);
          currentSecret=rotated;revision='2026-01-01T00:00:02Z';
          items=[{...items[0],updated_at:revision}];
          return route.fulfill({json:{id:destinationId,updated_at:revision,projection_state:'pending'}});
        case 'delete':
          if(protectedDelete)return route.fulfill({status:409,json:{detail:'Pause it instead to preserve history.'}});
          items=[];
          return route.fulfill({status:204,body:''});
      }
      return route.fulfill({status:400,json:{detail:'Unknown action'}});
    }
    if(url.searchParams.get('section')==='billing')return route.fulfill({json:{allowance:{effective_plan:'team',events_remaining:37}}});
    if(url.searchParams.get('section')==='logs')return route.fulfill({json:{results:[],count:0,hasNext:false}});
    if(url.searchParams.get('section')==='destinations')return route.fulfill({json:{results:items,count:items.length,page:1,hasNext:false,hasPrevious:false,capabilities:{create:true,edit:true,remove:true,rotate:true,reveal:true,test:true,standardWebhooks:true}}});
    if(url.searchParams.has('section'))return route.fulfill({json:{usage:{allowance:{effective_plan:'team',events_remaining:37}},metrics:null}});
    return route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},capabilities:{create:true,deletion:true},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,account_name:'Fixture Workspace',name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard?mode=production&section=destinations');
  await page.getByRole('button',{name:'Register Destination',exact:true}).click();
  await expect(page.getByRole('button',{name:'Register Destination',exact:true})).toBeVisible();
  const dialog=page.getByRole('dialog');
  await dialog.getByLabel('Destination Name').fill('Live Receiver');
  await dialog.getByLabel('HTTPS Receiver URL').fill('https://receiver.example.invalid/webhook');
  await expect(dialog.getByLabel('Signing Protocol')).toHaveValue('hookstride_hmac');
  await dialog.getByLabel('Signing Protocol').selectOption('standard_webhooks');
  await dialog.getByRole('button',{name:'Create Destination',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Live Receiver',exact:true})).toBeVisible();
  await expect(page.getByText(secret,{exact:true})).toHaveCount(0);
  const copy=page.getByRole('button',{name:'Copy Signing Secret',exact:true});
  await expect(copy).toBeEnabled();
  await copy.click();
  await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe(secret);
  await expect(page.getByText(secret,{exact:true})).toHaveCount(0);
  await page.getByRole('button',{name:'Reveal Signing Secret',exact:true}).click();
  await expect(page.getByTestId('one-time-destination-secret')).toHaveText(secret);
  await page.getByRole('button',{name:'Hide Signing Secret',exact:true}).click();
  await expect(copy).toBeEnabled();
  await expect(page.getByText(secret,{exact:true})).toHaveCount(0);
  const testId = '4d444444-4444-4444-4444-444444444444';
  const requests: Record<string,unknown>[] = [];
  await page.route('**/api/projects/'+projectId+'/destinations/'+destinationId+'/go-test*',async route=>{
    const request=route.request();
    expect(request.headers()['x-hookstride-delivery-key']).toBeUndefined();
    if(request.method()==='GET')return route.fulfill({status:200,json:{project:projectId,destination:destinationId,
      workflow:'destination_quick_test_v1',authorization:'dashboard_session',dispatch:'live'}});
    const body=request.postDataJSON();
    expect(Object.keys(body)).toEqual(['request_id']);
    requests.push(body);
    if(requests.length===1) return route.fulfill({status:503,json:{detail:'Confirmation unavailable'}});
    return route.fulfill({status:202,json:{id:testId,project:projectId,destination:destinationId,request_id:body.request_id,workflow:'destination_quick_test_v1',authorization:'dashboard_session'}});
  });
  await page.getByRole('button',{name:'Test',exact:true}).click();
  const testDialog=page.getByRole('dialog',{name:'Send signed test event'});
  await expect(testDialog.getByLabel('Project delivery API key')).toHaveCount(0);
  await testDialog.getByRole('button',{name:'Send signed test'}).click();
  await expect(testDialog.getByRole('alert')).toContainText('Retry this same test');
  await expect(testDialog.getByLabel('Project delivery API key')).toHaveCount(0);
  await testDialog.getByRole('button',{name:'Cancel'}).click();
  const navigation=page.locator('nav');
  await navigation.getByRole('button',{name:/Delivery Inspector/}).click();
  await expect(testDialog).toHaveCount(0);
  await navigation.getByRole('button',{name:/Destinations/}).click();
  await page.getByRole('button',{name:'Test',exact:true}).click();
  await expect(testDialog.getByLabel('Project delivery API key')).toHaveCount(0);
  await testDialog.getByRole('button',{name:'Send signed test'}).click();
  await expect(testDialog.getByRole('status')).toContainText('Signed test accepted for delivery');
  await expect(testDialog.getByRole('status')).toContainText(testId);
  expect(requests[0].request_id).toBe(requests[1].request_id);
  await testDialog.getByRole('button',{name:'Done'}).click();
  await page.getByRole('button',{name:'Test',exact:true}).click();
  await expect(testDialog.getByLabel('Project delivery API key')).toHaveCount(0);
  await testDialog.getByRole('button',{name:'Send signed test'}).click();
  await expect(testDialog.getByRole('status')).toContainText('Signed test accepted for delivery');
  expect(requests[2].request_id).not.toBe(requests[1].request_id);
  await testDialog.getByRole('button',{name:'Done'}).click();
  await page.getByRole('button',{name:'Pause',exact:true}).click();
  await expect(page.getByRole('button',{name:'Test',exact:true})).toBeDisabled();
  await expect(page.getByRole('button',{name:'Resume',exact:true})).toBeEnabled();
  await page.getByRole('button',{name:'Resume',exact:true}).click();
  await expect(page.getByRole('button',{name:'Pause',exact:true})).toBeEnabled();
  await page.getByRole('button',{name:'Auto-Replay: Off (Opt-in)',exact:true}).click();
  await expect(page.getByRole('button',{name:'Auto-Replay: Enabled',exact:true})).toBeEnabled();
  await page.getByRole('button',{name:'Edit destination Live Receiver'}).click();
  await dialog.getByLabel('Display name').fill('Renamed Receiver');
  await dialog.getByRole('button',{name:'Save Changes'}).click();
  await expect(page.getByRole('heading',{name:'Renamed Receiver',exact:true})).toBeVisible();
  page.once('dialog',d=>d.accept());
  await page.getByRole('button',{name:'Rotate Signing Secret',exact:true}).click();
  await expect(page.getByText(/Update the receiving endpoint with the current signing secret/)).toBeVisible();
  await expect(page.getByText(rotated,{exact:true})).toHaveCount(0);
  await copy.click();
  await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe(rotated);
  await page.getByRole('button',{name:'Reveal Signing Secret',exact:true}).click();
  await expect(page.getByTestId('one-time-destination-secret')).toHaveText(rotated);
  await page.getByRole('button',{name:'Hide Signing Secret',exact:true}).click();
  await page.getByRole('button',{name:'Delete destination Renamed Receiver'}).click();
  await dialog.getByRole('button',{name:'Confirm Deletion'}).click();
  await expect(page.getByText('Pause it instead to preserve history.',{exact:true})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Renamed Receiver',exact:true})).toBeVisible();
  protectedDelete=false;
  await dialog.getByRole('button',{name:'Confirm Deletion'}).click();
  await expect(page.getByRole('heading',{name:'No outbound destinations yet'})).toBeVisible();
  expect(writes.map(x=>x.destination_action)).toEqual(['create','reveal','reveal','status','status','auto_replay','edit','rotate','reveal','reveal','delete','delete']);
  expect(writes.every(x=>x.project_id===projectId)).toBe(true);
  expect(writes[0].signing_protocol).toBe('standard_webhooks');
  expect(writes.slice(1).some(x=>x.signing_protocol!==undefined)).toBe(false);
  const stored=await page.evaluate(()=>JSON.stringify(localStorage));
  expect(stored).not.toContain(secret);
  expect(stored).not.toContain(rotated);
});

test('delivery throughput uses all four exact ranges with real stacked outcomes', async ({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const windows = {'1h':[600,6],'24h':[14400,6],'7d':[86400,7],'30d':[432000,6]} as const;
  const requested:string[]=[];
  let denyLong=false;
  await page.route('**/api/dashboard/live**',async route=>{
    const url=new URL(route.request().url());
    const section=url.searchParams.get('section');
    if(section==='throughput'){
      const window=url.searchParams.get('window') as keyof typeof windows;
      expect(url.searchParams.get('project')).toBe(projectId);
      requested.push(window);
      if(window==='30d'&&denyLong)return route.fulfill({status:403,json:{detail:'This time range is unavailable on your current plan.'}});
      const [seconds,size]=windows[window];
      const end=Date.parse('2026-12-17T12:00:00Z'), start=end-seconds*1000*size;
      return route.fulfill({json:{project:projectId,window,start:new Date(start).toISOString(),end:new Date(end).toISOString(),
        buckets:Array.from({length:size},(_,i)=>({start:new Date(start+i*seconds*1000).toISOString(),delivered:i+1,retried:i+10,failed:i+20}))}});
    }
    if(section)return route.fulfill({json:{usage:{allowance:{effective_plan:'team'}},metrics:null}});
    return route.fulfill({json:{user:{id:'70ab5928-40d4-4d30-8f20-9f75851fc912',public_id:'70ab5928-40d4-4d30-8f20-9f75851fc912',email:'fixture@example.invalid',first_name:'Fixture',last_name:'User'},memberships:[{account_id:workspaceId,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:projectId,account_id:workspaceId,name:'Backend Project',slug:'backend-project',environment:'production',role:'owner',is_active:true,workspace_plan_features:{version:1,plan:"flex",retention_days:30,included:{advanced_analytics:false}}}]}});
  });
  await page.goto('/dashboard?mode=production&section=overview');
  const card=page.getByRole('heading',{name:'Delivery Throughput & Retry Outcomes'}).locator('../..').locator('..');
  for(const [range,expected] of [['24h',6],['1h',6],['7d',7],['30d',6]] as const){
    await card.getByRole('button',{name:range,exact:true}).click();
    await expect(card.getByRole('button',{name:range,exact:true})).toHaveAttribute('aria-pressed','true');
    await expect.poll(()=>requested.at(-1)).toBe(range);
    await expect(card.locator('[title^="Retried:"]')).toHaveCount(expected);
    await expect(card.getByTitle('Retried: 10',{exact:true})).toBeVisible();
  }
  await card.getByRole('button',{name:'1h',exact:true}).click();
  await expect.poll(()=>requested.at(-1)).toBe('1h');
  denyLong=true;
  await card.getByRole('button',{name:'30d',exact:true}).click();
  await expect(card.getByText('This time range is unavailable on your current plan.')).toBeVisible();
  await expect(card.locator('[title^="Retried:"]')).toHaveCount(0);
  const before=requested.length;
  await page.locator('aside').getByRole('button',{name:'Testing',exact:true}).click();
  await expect(page.getByText(/Testing is a local simulation/)).toBeVisible();
  await expect(page.getByText('This time range is unavailable on your current plan.')).toHaveCount(0);
  await expect(page.getByText('backend-project',{exact:true})).toHaveCount(0);
  expect(requested.length).toBe(before);
});

test("slow destinations no longer stop overview or fan out unrelated requests; late project data is discarded", async ({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  const production=projectId, site='http://127.0.0.1:3213';
  const second="44444444-4444-4444-4444-444444444444";
  const firstDestination="55555555-5555-5555-5555-555555555555";
  const secondDestination="66666666-6666-6666-6666-666666666666";
  const identity={user:{id:"70ab5928-40d4-4d30-8f20-9f75851fc912",public_id:"70ab5928-40d4-4d30-8f20-9f75851fc912",email:"matrix@example.invalid"},
    memberships:[{account_id:workspaceId,account_name:"Resource fixture workspace",role:"owner"}],capabilities:{}};
  const project=(id:string,name:string,environment="production")=>({
    id,name,slug:name.toLowerCase().replaceAll(" ","-"),environment,account_id:workspaceId,role:"owner",is_active:true,
  });
  const usage={allowance:{effective_plan:"free",event_quota:50000,events_remaining:49950,allowance_window:"calendar_month",workspace_monthly_events:17}};
  const overview={usage,metrics:{events:{total:17,terminal_success_rate:100}}};
  const receiver=(id:string,name:string)=>({id,name,url:"https://receiver.example.invalid",is_active:true});
  const receipt=(id:string,name:string)=>({results:[receiver(id,name)],hasNext:false,count:1,capabilities:{}});
  function hold() { let release=()=>{}; const pending=new Promise<void>(resolve=>{release=resolve;}); return {pending,release}; }
  const slow=hold(), late=hold(), oldResponseFinished=hold(), activeReads:string[]=[];
  let firstRequests=0;
  await page.route("**/api/dashboard/delivery-stream**",route=>route.fulfill({status:204}));
  await page.route("**/api/dashboard/live**", async route=>{
    const query=new URL(route.request().url()).searchParams, part=query.get("section"), selected=query.get("project");
    if(!part)return route.fulfill({json:{...identity,projects:[project(production,"Old project"),project(second,"New project")]}});
    activeReads.push(part+":"+selected);
    if(part==="overview")return route.fulfill({json:overview});
    if(part==="logs")return route.fulfill({json:{results:[],count:0,hasNext:false}});
    if(part==="destinations"){
      if(selected===production){
        const first=++firstRequests===1;
        await (first?slow:late).pending;
        try {
          await route.fulfill({json:receipt(firstDestination,"Old receiver")});
        } catch {
          // Switching project may cancel this already obsolete browser request.
        } finally {
          if(first)oldResponseFinished.release();
        }
        return;
      }
      return route.fulfill({json:receipt(secondDestination,"New receiver")});
    }
    return route.fulfill({json:{}});
  });
  try {
    await page.goto("/dashboard?mode=production&section=overview");
    await expect.poll(()=>firstRequests).toBe(1);
    await expect(page.getByText("Total Accepted (24h)",{exact:true})).toBeVisible();
    await expect(page.getByText("17",{exact:true})).toBeVisible();
    await expect(page.getByRole("status",{name:"Loading destinations",exact:true})).toBeVisible();
    await expect(page.getByText(/No destination endpoints registered/)).toHaveCount(0);
    expect(activeReads).not.toContain("sources:"+production);
    expect(activeReads).not.toContain("replay-capabilities:"+production);
    await page.evaluate(()=>{document.documentElement.dataset.perfFixture="same document";});
    await page.locator("aside nav").getByRole("button",{name:/^Destinations/}).click();
    await expect(page.getByRole("status",{name:"Loading destinations",exact:true})).toBeVisible();
    await page.locator("aside select").selectOption(second);
    await expect(page.getByRole("heading",{name:"New receiver",exact:true})).toBeVisible();
    slow.release();
    late.release();
    await oldResponseFinished.pending;
    await expect(page.getByRole("heading",{name:"New receiver",exact:true})).toBeVisible();
    await expect(page.getByRole("heading",{name:"Old receiver",exact:true})).toHaveCount(0);
    await expect(page.locator("html")).toHaveAttribute("data-perf-fixture","same document");
    await expect(page).toHaveURL(site+"/dashboard?mode=production&section=destinations");
  } finally {slow.release();late.release();}
});

test("Production links connect routing, notifications, support and account tokens",async({page,context})=>{
  await context.addCookies([{name:"hookstride_web_session",value:fixtureCookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  const errors:string[]=[];
  page.on("pageerror",error=>errors.push(error.message));
  await page.route("**/api/dashboard/live**",route=>{
    const section=new URL(route.request().url()).searchParams.get("section");
    if(section==="reference-routing")return route.fulfill({json:{sources:[],bindings:[],keys:[],destinations:[],capabilities:{}}});
    if(section)return route.fulfill({json:{results:[],count:0,hasNext:false,capabilities:{}}});
    return route.fulfill({json:{
      user:{public_id:"70ab5928-40d4-4d30-8f20-9f75851fc912",email:"fixture@example.invalid"},
      memberships:[{account_id:workspaceId,account_name:"Fixture",role:"owner"}],
      projects:[{id:projectId,account_id:workspaceId,account_name:"Fixture",name:"Backend Project",slug:"backend-project",environment:"production",role:"owner",is_active:true}]
    }});
  });
  await page.route("**/api/dashboard/routing?**",route=>route.fulfill({json:{sources:[],routes:[],destinations:[],capabilities:{preview:true}}}));
  await page.route("**/api/control/security/management-tokens?**",route=>route.fulfill({json:{tokens:[],has_more:false,next_page:null}}));
  await page.route("**/api/support/ai?history=1&project_id=*",route=>route.fulfill({json:{conversations:[{conversation:"fixture",title:"My delivery question"}]}}));
  await page.goto("/dashboard?mode=production&section=routing");
  await expect(page.getByText("Delivery Transformations",{exact:true})).toBeVisible();
  await expect(page.getByText("Reference Routing",{exact:true})).toBeVisible();
  const nav=page.locator("aside nav");
  await page.route("**/api/dashboard/live?section=local-preview&**",route=>route.fulfill({json:{available:true}}));
  await page.route("**/api/dashboard/live?section=sources&**",route=>{
    const params=new URL(route.request().url()).searchParams;
    const name=[params.get("sourceStatus"),params.get("sourceSort"),params.get("sourceQuery")].join("-");
    return route.fulfill({json:{sources:[{id:projectId,name,provider:"github",runtime:"go",is_active:true}],
      sourcePagination:{count:1,page:1,limit:10,providerCounts:{github:1}},routes:[],capabilities:{localPreview:true}}});
  });
  await nav.getByRole("button",{name:/Inbound Sources/}).click();
  await expect(page.locator("tr").getByText("-volume-",{exact:true})).toBeVisible();
  const guide=page.getByRole("region",{name:"Local Development"});
  await expect(guide).toHaveCount(1);
  const connections=page.getByRole("heading",{name:"Active Source-to-Destination Connections"});
  await expect(connections).toBeVisible();
  expect((await guide.boundingBox())!.y).toBeGreaterThan((await connections.boundingBox())!.y);
  await expect(guide.locator("summary")).toHaveCount(0);
  await guide.locator("select").selectOption(projectId);
  await expect(guide.getByText(/listen 8000/)).toBeVisible();
  const search=page.getByPlaceholder(/Filter sources by name/);
  const provider=page.getByRole("button",{name:/^GitHub.*1/});
  await provider.click();
  await provider.click();
  await page.getByRole("button",{name:"All (1)",exact:true}).click();
  await page.locator("select").filter({hasText:"Status: All"}).selectOption("Active");
  await expect(page.locator("tr").getByText("active-volume-",{exact:true})).toBeVisible();
  await page.locator("select").filter({hasText:"Sort: Name"}).selectOption("name");
  await expect(page.locator("tr").getByText("active-name-",{exact:true})).toBeVisible();
  await search.fill("needle");
  await expect(page.locator("tr").filter({hasText:"active-name-needle"})).toBeVisible();
  await expect(search).toBeFocused();
  await expect(guide).toHaveCount(1);
  await expect(guide.getByText(/listen 8000/)).toBeVisible();
  await page.route(url=>url.pathname.includes("/alerts"),route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith("/test"))return route.fulfill({status:429,json:{detail:"Test email limit reached (1 per hour). Try again next UTC hour."}});
    const json=path.endsWith("/recent")?{rows:[]}:path.endsWith("/mutes")?{results:[]}:
      path.endsWith("/channels")?{channels:[{kind:"email",configured:true,enabled:true,eligible:true}]}:{enabled:true};
    return route.fulfill({json});
  });
  await page.route("**/api/projects/*/recovery-alerts",route=>route.fulfill({status:404,json:{}}));
  await nav.getByRole("button",{name:/Alerts & Issues/}).click();
  await page.getByRole("button",{name:"Send test notification"}).click();
  await expect(page.getByText(/Test email limit reached/)).toBeVisible();
  await expect(page.getByText(/Some alert settings/)).toHaveCount(0);
  await expect(page.getByText("Notification activity and limits")).toBeVisible();
  await nav.getByRole("button",{name:/Support & Docs/}).click();
  await expect(page.getByRole("heading",{name:"Recents"})).toBeVisible();
  await expect(page.getByText("My delivery question")).toBeVisible();
  await expect(page.getByText("Project actions",{exact:true})).toHaveCount(0);
  await page.route("**/api/support/ai?conversation=fixture&project_id=*",route=>route.fulfill({
    json:{conversation:"fixture",project_id:projectId,messages:[
      {role:"user",content:"Where do I check?"},{role:"assistant",content:"Open Destinations."}
    ]}
  }));
  await page.getByText("My delivery question").click();
  await expect(page.getByText("Open Destinations.")).toBeVisible();
  await page.route("**/api/support/ai",route=>{
    expect(route.request().postDataJSON()).toMatchObject({conversation:"fixture",project_id:projectId,guidance_only:true});
    return route.fulfill({contentType:"text/event-stream",body:'event: delta\ndata: {"text":"Check its status. Open Delivery Inspector."}\n\nevent: done\ndata: {"id":"answer"}\n\n'});
  });
  await page.getByPlaceholder(/Ask about delivery errors/).fill("What next?");
  await page.getByRole("button",{name:"Ask AI"}).click();
  await expect(page.getByText("Check its status. Open Delivery Inspector.")).toBeVisible();
  await expect(page.locator("article").getByRole("button",{name:"Delivery Inspector"}).last()).toBeVisible();
  await page.locator("article").getByRole("button",{name:"Delivery Inspector"}).last().click();
  await expect(page).toHaveURL(/section=logs/);
  await nav.getByRole("button",{name:/Support & Docs/}).click();
  await expect(page.getByText("Open Destinations.")).toBeVisible();
  await page.getByRole("button",{name:/More options for My delivery/}).click();
  await expect(page.getByRole("button",{name:"Copy link"})).toBeVisible();
  await expect(page.getByRole("button",{name:"Share",exact:true})).toBeVisible();
  await expect(page.getByRole("button",{name:"Delete",exact:true})).toBeVisible();
  await nav.getByRole("button",{name:/API Keys & Security/}).click();
  await page.getByText("Account management tokens").click();
  await expect(page.getByText("No management tokens.")).toBeVisible();
  expect(errors).toEqual([]);
});

test("Production portal creates a private scoped link and renders the branded customer page", async({page,context})=>{
  await context.addCookies([{name:"hookstride_web_session",value:fixtureCookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  const brand={name:"Demo Store",accent:"#5555cc",hostname:"",logo:"",verified:false};
  const token="X".repeat(43);
  const expires=new Date(Date.now()+600000).toISOString();
  await page.route("**/api/dashboard/live**",route=>route.fulfill({json:{
    user:{public_id:"70ab5928-40d4-4d30-8f20-9f75851fc912",email:"fixture@example.invalid"},
    memberships:[{account_id:workspaceId,account_name:"Fixture",role:"owner"}],
    projects:[{id:projectId,account_id:workspaceId,account_name:"Fixture",name:"Store",slug:"store",environment:"production",role:"owner",is_active:true}]
  }}));
  await page.route("**/api/control/projects/*/portal-sessions",route=>{
    if(route.request().method()==="GET")return route.fulfill({json:{plan:"flex",brand,destinations:[
      {name:"Merchant",id:workspaceId,routes:[{id:projectId,event:"order.paid",source:"Store",enabled:true}]}
    ]}});
    if(route.request().method()==="PUT"){
      brand.name=route.request().postDataJSON().name;
      return route.fulfill({json:brand});
    }
    expect(route.request().postDataJSON()).toEqual({action:"issue",destination:workspaceId,routes:[projectId]});
    return route.fulfill({json:{token,expires}});
  });
  await page.goto("/dashboard?mode=production&section=portal");
  await page.getByLabel("Portal Brand Name").fill("Merchant One");
  await page.getByRole("button",{name:"Save branding"}).click();
  await expect(page.getByText("Workspace branding saved.")).toBeVisible();
  await page.getByRole("checkbox",{name:/order.paid/}).check();
  await page.getByText("Create customer link").click();
  const link=await page.getByLabel("Private portal link").inputValue();
  await page.route("**/api/customer-portal",route=>{
    expect(route.request().headers()["x-portal-session"]).toBe(token);
    expect(route.request().headers().cookie).toBeUndefined();
    const action=route.request().postDataJSON().action;
    return route.fulfill({json:{brand,expires,receiver:"example.org",subscriptions:[
      {id:projectId,event:"order.paid",enabled:action==="read"}
    ],receipt:action==="test"?projectId:null}});
  });
  await page.goto(link);
  await expect(page.getByRole("heading",{name:"Merchant One"})).toBeVisible();
  expect(page.url()).not.toContain(token);
  await page.getByRole("button",{name:/order.paid/}).click();
  await expect(page.getByText(/Saved. Delivery settings/)).toBeVisible();
  await page.getByRole("button",{name:"Send test event"}).click();
  await expect(page.getByText(/Test accepted/)).toBeVisible();
});

test("Portal DNS records are separately copyable and verify exact saved ownership on desktop and mobile", async({page,context})=>{
  await context.grantPermissions(["clipboard-read","clipboard-write"], {origin:"http://127.0.0.1:3213"});
  await context.addCookies([{name:"hookstride_web_session",value:fixtureCookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  const hostname="team.hooks.example.com";
  const proof="hookstride-portal=33333333-3333-3333-3333-333333333333";
  const record={type:"TXT",name:"_hookstride-portal."+hostname,value:proof,ttl:null};
  const expires=new Date(Date.now()+86400000).toISOString();
  let brand={name:"Merchant",accent:"#6366f1",logo:"",hostname,proof,verified:false,
    dns_records:[record],verification_expires_at:null as string|null,routing_status:"merchant_proxy_required"};
  const writes:unknown[]=[];
  let deny=true;
  await page.route("**/api/dashboard/live**",route=>route.fulfill({json:{
    user:{id:12,email:"fixture@example.invalid"},capabilities:{},
    memberships:[{account_id:workspaceId,account_name:"Fixture",role:"owner"}],
    projects:[{id:projectId,account_id:workspaceId,account_name:"Fixture",name:"Store",slug:"store",environment:"production",role:"owner",is_active:true}]
  }}));
  await page.route("**/api/control/projects/*/portal-sessions",route=>{
    if(route.request().method()==="GET")return route.fulfill({json:{plan:"team",domain_access:true,brand,destinations:[]}});
    const body=route.request().postDataJSON();writes.push(body);
    expect(body).toEqual({action:"verify"});
    if(deny)return route.fulfill({status:400,json:{detail:"TXT proof not found. Check DNS and retry."}});
    brand={...brand,verified:true,verification_expires_at:expires};
    return route.fulfill({json:{verified:true,verification_expires_at:expires}});
  });
  await page.goto("/dashboard?mode=production&section=portal");
  const section=page.getByRole("region",{name:"DNS records"});
  await expect(section.getByText("Pending verification")).toBeVisible();
  for(const [label,value] of [["Type",record.type],["Name",record.name],["Value",record.value]]){
    await expect(section.getByRole("textbox",{name:"DNS record "+label})).toHaveValue(value);
    await section.getByRole("button",{name:"Copy DNS record "+label}).click();
    await expect(page.getByRole("status").filter({hasText:"DNS "+label+" copied"})).toBeVisible();
    expect(await page.evaluate(()=>navigator.clipboard.readText())).toBe(value);
  }
  await page.evaluate(()=>{
    Object.defineProperty(navigator.clipboard,"writeText",{
      configurable:true,value:()=>Promise.reject(new DOMException("Denied","NotAllowedError")),
    });
  });
  const manual=section.getByRole("textbox",{name:"DNS record Value"});
  await section.getByRole("button",{name:"Copy DNS record Value"}).click();
  await expect(page.getByRole("status").filter({hasText:"DNS value selected for manual copy"})).toBeVisible();
  await expect(manual).toBeFocused();
  expect(await manual.evaluate((field:HTMLInputElement)=>[field.selectionStart,field.selectionEnd])).toEqual([0,proof.length]);
  await expect(section.getByText("Auto or DNS provider default")).toBeVisible();
  await expect(section.getByText("HTTPS setup is separate.")).toBeVisible();
  await expect(section.getByText(/Automatic DNS setup is not yet connected/)).toBeVisible();
  await expect(section.getByRole("button",{name:/Configure automatically/})).toHaveCount(0);
  await section.getByRole("button",{name:"Verify domain",exact:true}).click();
  await expect(page.getByRole("status").filter({hasText:"TXT proof not found"})).toBeVisible();
  await expect(section.getByText("Pending verification")).toBeVisible();
  deny=false;
  await section.getByRole("button",{name:"Verify domain",exact:true}).click();
  await expect(section.getByText("Ownership verified",{exact:true})).toBeVisible();
  await expect(section.getByRole("button",{name:"Renew verification"})).toBeVisible();
  await expect(section.getByText("Expires",{exact:false})).toBeVisible();
  expect(writes).toEqual([{action:"verify"},{action:"verify"}]);

  await page.setViewportSize({width:360,height:800});
  await expect(section).toBeVisible();
  for(const label of ["Type","Name","Value"]){
    const input=section.getByRole("textbox",{name:"DNS record "+label});
    const copy=section.getByRole("button",{name:"Copy DNS record "+label});
    await expect(input).toBeVisible();
    await expect(copy).toBeVisible();
    const box=await copy.boundingBox();
    expect(box&&box.x+box.width).toBeLessThanOrEqual(360);
  }
  await page.getByLabel(/Custom Domain · One per workspace/).fill("new.example.com");
  await expect(section).toHaveCount(0);
});

test("Local Development retries temporary verification failures and distinguishes denied or expired sessions",async({page,context})=>{
  await context.addCookies([{name:"hookstride_web_session",value:fixtureCookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  const attempts:number[]=[];
  let scenario:"recover"|"rate"|"timeout"|"invalid"|"invalid-rate"|"invalid-body"|"denied"|"expired"="recover";
  await page.route("**/api/dashboard/live**",route=>{
    const section=new URL(route.request().url()).searchParams.get("section");
    if(section==="local-preview"){
      attempts.push(Date.now());
      if(scenario==="recover"&&attempts.length===1)return route.fulfill({status:503,json:{available:false,reason:"unavailable"}});
      if(scenario==="rate"&&attempts.length===1)return route.fulfill({status:429,headers:{"Retry-After":"1"},json:{available:false}});
      if(scenario==="timeout"&&attempts.length===1)return route.abort("timedout");
      if(scenario==="invalid")return route.fulfill({status:502,json:{available:false,reason:"invalid"}});
      if(scenario==="invalid-rate")return route.fulfill({status:429,headers:{"Retry-After":"1.5"},json:{available:false}});
      if(scenario==="invalid-body")return route.fulfill({json:[{available:true}]});
      if(scenario==="denied")return route.fulfill({status:403,json:{available:false,reason:"restricted"}});
      if(scenario==="expired")return route.fulfill({status:401,json:{available:false,reason:"session"}});
      return route.fulfill({json:{available:true}});
    }
    if(section==="sources")return route.fulfill({json:{sources:[{id:projectId,name:"Preview source",provider:"github",runtime:"go",is_active:true}],sourcePagination:{count:1,page:1,limit:12,providerCounts:{github:1}},routes:[],capabilities:{localPreview:true}}});
    if(section)return route.fulfill({json:{results:[],count:0,hasNext:false,capabilities:{}}});
    return route.fulfill({json:{user:{public_id:"70ab5928-40d4-4d30-8f20-9f75851fc912",email:"fixture@example.invalid"},memberships:[{account_id:workspaceId,account_name:"Fixture",role:"owner"}],projects:[{id:projectId,account_id:workspaceId,account_name:"Fixture",name:"Backend Project",slug:"backend-project",environment:"production",role:"owner",is_active:true}]}});
  });
  await page.route("**/api/dashboard/routing?**",route=>route.fulfill({json:{sources:[],routes:[],destinations:[],capabilities:{preview:true}}}));
  const guide=page.getByRole("region",{name:"Local Development"});
  for(const state of ["recover","rate","timeout"] as const){
    scenario=state;attempts.length=0;
    await page.goto("/dashboard?mode=production&section=sources");
    await expect(guide.getByLabel("Development source")).toBeVisible();
    expect(attempts).toHaveLength(2);
    if(state==="rate")expect(attempts[1]-attempts[0]).toBeGreaterThanOrEqual(950);
    await guide.getByLabel("Development source").selectOption(projectId);
    await expect(guide.getByText(/listen 8000/)).toBeVisible();
  }
  for(const [state,message] of [["invalid",/Couldn’t verify local forwarding/],["invalid-rate",/Couldn’t verify local forwarding/],["invalid-body",/Couldn’t verify local forwarding/],["denied",/requires the development API/],["expired",/session is no longer valid/]] as const){
    scenario=state;attempts.length=0;
    await page.goto("/dashboard?mode=production&section=sources");
    await expect(guide.getByText(message)).toBeVisible();
    await expect(guide.getByLabel("Development source")).toHaveCount(0);
    await expect(guide.getByText(/listen 8000/)).toHaveCount(0);
    expect(attempts).toHaveLength(1);
  }
});

for(const transition of ["project","mode-account"] as const)test("Local Development discards an obsolete "+transition+" verification",async({page,context})=>{
  await context.addCookies([{name:"hookstride_web_session",value:fixtureCookie(),url:"http://127.0.0.1:3213",httpOnly:true}]);
  const second="99999999-9999-4999-8999-999999999999";
  let nextActor=false;
  let release!:()=>void,start!:()=>void;
  const firstStarted=new Promise<void>(resolve=>start=resolve);
  const pending=new Promise<void>(resolve=>release=resolve);
  await page.route("**/api/dashboard/live**",async route=>{
    const params=new URL(route.request().url()).searchParams;
    const section=params.get("section"),id=params.get("project");
    if(section==="local-preview"){
      if(id===projectId&&!nextActor){start();await pending;return route.fulfill({json:{available:true}}).catch(()=>undefined);}
      return route.fulfill({status:403,json:{available:false,reason:"restricted"}});
    }
    if(section==="sources")return route.fulfill({json:{sources:[{id:id,name:"Source "+id,provider:"github",runtime:"go",is_active:true}],sourcePagination:{count:1,page:1,limit:12,providerCounts:{github:1}},routes:[],capabilities:{localPreview:true}}});
    if(section)return route.fulfill({json:{results:[],count:0,hasNext:false,capabilities:{}}});
    return route.fulfill({json:{user:{public_id:nextActor?"bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb":"70ab5928-40d4-4d30-8f20-9f75851fc912",email:"fixture@example.invalid"},memberships:[{account_id:workspaceId,account_name:"Fixture",role:"owner"}],projects:[projectId,second].map(id=>({id,account_id:workspaceId,account_name:"Fixture",name:id===projectId?"First project":"Second project",slug:id,environment:"production",role:"owner",is_active:true}))}});
  });
  await page.route("**/api/dashboard/routing?**",route=>route.fulfill({json:{sources:[],routes:[],destinations:[],capabilities:{preview:true}}}));
  const guide=page.getByRole("region",{name:"Local Development"});
  try {
    await page.goto("/dashboard?mode=production&section=sources");
    await firstStarted;
    await expect(guide.getByRole("status",{name:"Checking local forwarding"})).toBeVisible();
    if(transition==="project")await page.locator("aside select").selectOption(second);
    else {
      await page.locator("aside").getByRole("button",{name:"Testing",exact:true}).click();
      await expect(guide).toHaveCount(0);
      nextActor=true;
      await context.addCookies([{name:"hookstride_web_session",value:fixtureCookie("whrctl_fixture_not_real"),url:"http://127.0.0.1:3213",httpOnly:true}]);
      await page.locator("aside").getByRole("button",{name:"Production",exact:true}).click();
      await expect(page).toHaveURL(/mode=production/);
    }
    await expect(guide.getByText(/requires the development API/)).toBeVisible();
    release();
    await expect(guide.getByLabel("Development source")).toHaveCount(0);
    await expect(guide.getByText(/listen 8000/)).toHaveCount(0);
  }finally{release();}
});

test("customer portal scopes history, replay and endpoint creation to the granted link",async({page})=>{
  const token="A".repeat(43), endpoint="33333333-3333-4333-8333-333333333333";
  const routeId="44444444-4444-4444-8444-444444444444";
  const eventId="55555555-5555-4555-8555-555555555555";
  const child="66666666-6666-4666-8666-666666666666";
  const calls:Array<Record<string,unknown>>=[];
  const endpoints=[{id:endpoint,name:"Orders",url:"https://receiver.example.org/hook",
    revision:"2026-12-30T10:00:00Z",subscriptions:[{id:routeId,event:"order.paid",enabled:true}]}];
  await page.route("**/api/customer-portal",async route=>{
    expect(route.request().headers()["x-portal-session"]).toBe(token);
    const body=route.request().postDataJSON();calls.push(body);
    if(body.action==="read")return route.fulfill({json:{
      brand:{name:"Merchant",accent:"#6366f1",logo:""},receiver:"receiver.example.org",
      destination:endpoint,expires:new Date(Date.now()+600000).toISOString(),
      capabilities:["history","replay","manage_endpoints"],endpoints,
      subscriptions:[{id:routeId,event:"order.paid",enabled:true}],
    }});
    if(body.action==="history")return route.fulfill({json:{results:[
      {id:eventId,event_type:"order.paid",status:"failed"}],has_previous:false,has_next:false}});
    if(body.action==="history_detail")return route.fulfill({json:{id:eventId,attempts:[
      {attempt_number:1,status_code:503,duration_ms:42}]}});
    if(body.action==="replay")return route.fulfill({json:{id:"replayed-id",source_id:eventId}});
    if(body.action==="endpoint_create"){
      endpoints.push({id:child,name:"Child",url:"https://child.example.org/hook",
        revision:"2026-12-30T10:00:01Z",subscriptions:[]});
      return route.fulfill({status:201,json:{destination:child,signing_secret:"fixture-new-secret"}});
    }
    return route.fulfill({status:400,json:{detail:"Unexpected action"}});
  });
  await page.goto("/portal#"+token);
  await page.getByRole("button",{name:"Load deliveries"}).click();
  await page.getByRole("button",{name:"View attempts"}).click();
  await expect(page.getByText("Attempt 1 · HTTP 503 · 42 ms")).toBeVisible();
  page.once("dialog",dialog=>dialog.accept());
  await page.getByRole("button",{name:"Replay",exact:true}).click();
  await expect(page.getByText("Replay accepted · replayed-id")).toBeVisible();
  await page.getByPlaceholder("Endpoint name").fill("Child");
  await page.getByPlaceholder("https://receiver.example.com").fill("https://child.example.org/hook");
  await page.getByRole("checkbox",{name:"Include order.paid"}).check();
  await page.getByRole("button",{name:"Create endpoint",exact:true}).click();
  await expect(page.getByLabel("New signing secret")).toHaveValue("fixture-new-secret");
  await expect(page.getByLabel("Customer endpoint")).toHaveValue(child);
  expect(calls.find(c=>c.action==="history")).toMatchObject({destination:endpoint,page:1});
  expect(calls.find(c=>c.action==="replay")).toMatchObject({destination:endpoint,event:eventId});
  expect(calls.find(c=>c.action==="endpoint_create")).toMatchObject({routes:[routeId]});
});
