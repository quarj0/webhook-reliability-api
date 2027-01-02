import { test, expect } from '@playwright/test';
import { createCipheriv, createHash, randomBytes } from 'node:crypto';

type StreamFixture = EventTarget & {
  closed: boolean;
  url: string;
  onerror: ((event: Event) => void) | null;
};
type StreamWindow = Window & { __deliveryStreams: StreamFixture[] };

const project='11111111-1111-4111-8111-111111111111';
const account='22222222-2222-4222-8222-222222222222';
const endpoint='33333333-3333-4333-8333-333333333333';
const event='44444444-4444-4444-8444-444444444444';
function fixtureCookie(){
  const secret=process.env.HOOKSTRIDE_SESSION_SECRET || 'replacement-dashboard-test-only-session-secret-123456789';
  const iv=randomBytes(12),cipher=createCipheriv('aes-256-gcm',createHash('sha256').update(secret).digest(),iv);
  const body=Buffer.concat([cipher.update(JSON.stringify({version:1,token:'whrctl_fixture_not_a_real_token',expiresAt:Date.now()+1200000})),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),body]).toString('base64url');
}

test('mounted Production inspector and overview pause closes SSE and resume catches up without resetting filters',async({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  // A deterministic EventSource transport fixture for the mounted UI. The
  // actual relay framing, auth, revocation and disconnect are tested separately
  // against the real Next route in tests/delivery-stream/check.mjs.
  await page.addInitScript(()=>{
    const instances:StreamFixture[]=[];
    class FixtureSource extends EventTarget{
      closed=false;onerror:StreamFixture["onerror"]=null;url:string;
      constructor(url:string){super();this.url=url;instances.push(this);}
      close(){this.closed=true;}
    }
    Object.defineProperty(window,"EventSource",{value:FixtureSource,configurable:true});
    (window as unknown as StreamWindow).__deliveryStreams=instances;
  });
  let version=1,logs=0;
  const row=()=>({id:event,event_type:'invoice.paid.v'+version,endpoint,destination_name:'Fixture Receiver',origin:'api',status:'delivered',attempt_count:1,created_at:'2026-12-21T10:00:00Z'});
  await page.route('**/api/dashboard/account?*',r=>r.fulfill({status:503,json:{detail:'Unavailable'}}));
  await page.route('**/api/dashboard/live**',r=>{
    const section=new URL(r.request().url()).searchParams.get('section');
    if(section==='logs'){logs++;return r.fulfill({json:{results:[row()],count:1,page:1,hasNext:false}});}
    if(section==='event-detail')return r.fulfill({json:{event:row(),endpoint_url:'https://receiver.example.invalid',payload_json:'{"fixture":"private"}',attempts:[{attempt_number:1,status_code:200,duration_ms:45,created_at:'2026-12-21T10:00:01.123Z'}]}});
    if(section==='destinations')return r.fulfill({json:{results:[],count:0,hasNext:false,capabilities:{}}});
    if(section==='sources')return r.fulfill({json:{sources:[],routes:[],capabilities:{}}});
    if(section)return r.fulfill({json:{usage:{allowance:{effective_plan:'team',events_remaining:100}},metrics:null}});
    return r.fulfill({json:{user:{id:"70ab5928-40d4-4d30-8f20-9f75851fc912",public_id:"70ab5928-40d4-4d30-8f20-9f75851fc912",email:'fixture@example.invalid'},capabilities:{},memberships:[{account_id:account,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:project,account_id:account,account_name:'Fixture Workspace',name:'Fixture Project',slug:'fixture-project',environment:'production',role:'owner',is_active:true}]}});
  });
  const streams=()=>page.evaluate(()=>(window as unknown as StreamWindow).__deliveryStreams.map(s=>({closed:s.closed,url:s.url})));
  const emit=(index:number,name:string)=>page.evaluate(({index,name})=>{(window as unknown as StreamWindow).__deliveryStreams[index].dispatchEvent(new MessageEvent(name,{data:'{}'}));},{index,name});
  await page.goto('/dashboard?mode=production&section=overview');
  await expect.poll(async()=>(await streams()).length).toBe(1);
  expect((await streams())[0].url).toContain(project);
  await emit(0,'ready');
  await expect(page.getByText('Live updates active',{exact:true})).toBeVisible();
  const overviewPause=page.getByRole('button',{name:'Pause',exact:true});
  await expect(overviewPause).toBeEnabled();
  await overviewPause.click();
  await expect(page.getByRole('button',{name:'Resume',exact:true})).toBeVisible();
  await expect.poll(async()=>(await streams())[0].closed).toBe(true);
  const stopped=logs;version=2;await emit(0,'invalidate');await page.waitForTimeout(350);expect(logs).toBe(stopped);
  const nav=page.locator('nav');await nav.getByRole('button',{name:/Delivery Inspector/}).click();
  await expect(page.getByRole('button',{name:'Resume',exact:true})).toBeVisible();
  const search=page.getByPlaceholder(/Search event IDs, types, destination, idempotency or HTTP status/);await search.fill('invoice.paid');
  await page.getByRole('button',{name:'Resume',exact:true}).click();
  await expect.poll(async()=>(await streams()).length).toBe(2);
  await emit(1,'ready');
  await expect(page.getByText('invoice.paid.v2',{exact:true})).toBeVisible();
  await expect(search).toHaveValue('invoice.paid');
  await expect(page.getByText('Live updates active',{exact:true})).toBeVisible();
  version=3;await emit(1,'invalidate');
  await expect(page.getByText('invoice.paid.v3',{exact:true})).toBeVisible();
  await expect(page.getByText('invoice.paid.v2',{exact:true})).toHaveCount(0);
  // A proxy may drop a healthy connection before the normal rotate frame.
  // Seven such recovered connections must not exhaust consecutive retries.
  let activeIndex=1;
  for(let drop=0;drop<7;drop++){
    await page.evaluate(index=>{(window as unknown as StreamWindow).__deliveryStreams[index].onerror?.(new Event('error'));},activeIndex);
    await expect.poll(async()=>(await streams())[activeIndex].closed).toBe(true);
    activeIndex++;
    await expect.poll(async()=>(await streams()).length).toBe(activeIndex+1);
    await emit(activeIndex,'ready');
    await expect(page.getByText('Live updates active',{exact:true})).toBeVisible();
  }
  await page.getByRole('button',{name:'Pause',exact:true}).click();
  await expect.poll(async()=>(await streams())[activeIndex].closed).toBe(true);
  const frozen=logs;version=4;await emit(activeIndex,'invalidate');await page.waitForTimeout(350);expect(logs).toBe(frozen);
  await expect(page.getByText('invoice.paid.v3',{exact:true})).toBeVisible();
  // Explicitly changing the query remains usable while paused.
  const manualQuery=page.waitForRequest(req=>new URL(req.url()).searchParams.get('q')==='invoice.paid.v4');
  await search.fill('invoice.paid.v4');
  await manualQuery;
  await expect(page.getByText('invoice.paid.v4',{exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'Resume',exact:true})).toBeVisible();
  await expect.poll(async()=>(await streams()).length).toBe(activeIndex+1);
  // Revocation must remove a previously loaded drawer as well as the list.
  await page.getByRole('button',{name:'Resume',exact:true}).click();
  activeIndex++;
  await expect.poll(async()=>(await streams()).length).toBe(activeIndex+1);
  await emit(activeIndex,'ready');
  await expect(page.getByText('Live updates active',{exact:true})).toBeVisible();
  await emit(activeIndex,'unavailable');
  activeIndex++;
  await expect.poll(async()=>(await streams()).length).toBe(activeIndex+1);
  const priorReads=logs;
  await emit(activeIndex,'unavailable');
  await expect(page.getByText('Live stream unavailable · checking deliveries every 30s',{exact:true})).toBeVisible();
  expect(logs).toBeGreaterThan(priorReads);
  await page.getByRole('button',{name:'Pause',exact:true}).click();
  await page.getByRole('button',{name:'Resume',exact:true}).click();
  activeIndex++;
  await expect.poll(async()=>(await streams()).length).toBe(activeIndex+1);
  await emit(activeIndex,'ready');
  await page.getByText(event,{exact:true}).click();
  await expect(page.getByTestId("inspector-payload")).toHaveText('{ "fixture": "private" }');
  await expect(page.locator('time[datetime="2026-12-21T10:00:01.123Z"]')).toHaveText('21 Dec 2026, 10:00:01 UTC');
  await emit(activeIndex,'denied');
  await expect.poll(async()=>(await streams())[activeIndex].closed).toBe(true);
  await expect(page.getByTestId("inspector-payload")).toHaveCount(0);
  await expect(page.getByText(/"fixture"\s*:\s*"private"/)).toHaveCount(0);
  await expect(page.getByText(event,{exact:true})).toHaveCount(0);
  await page.locator('aside').getByRole('button',{name:'Testing',exact:true}).click();
  await expect.poll(async()=>(await streams()).length).toBe(activeIndex+1);
});

test('a direct retained query denial clears an open drawer while the stream is paused',async({page,context})=>{
  await context.addCookies([{name:'hookstride_web_session',value:fixtureCookie(),url:'http://127.0.0.1:3213',httpOnly:true}]);
  await page.addInitScript(()=>{
    class FixtureSource extends EventTarget{
      closed=false;onerror:StreamFixture["onerror"]=null;
      close(){this.closed=true;}
    }
    Object.defineProperty(window,"EventSource",{value:FixtureSource,configurable:true});
  });
  const row={id:event,event_type:'invoice.paid',endpoint,destination_name:'Fixture Receiver',origin:'api',status:'delivered',attempt_count:1,created_at:'2026-12-21T10:00:00Z'};
  await page.route('**/api/dashboard/account?*',r=>r.fulfill({status:503,json:{detail:'Unavailable'}}));
  await page.route('**/api/dashboard/live**',r=>{
    const query=new URL(r.request().url()).searchParams;
    const section=query.get('section');
    if(section==='logs'&&query.get('q')==='invoice.denied')return r.fulfill({status:403,json:{detail:'Forbidden'}});
    if(section==='logs')return r.fulfill({json:{results:[row],count:1,page:1,hasNext:false}});
    if(section==='event-detail')return r.fulfill({json:{event:row,endpoint_url:'https://receiver.example.invalid',payload_json:'{"fixture":"private"}',attempts:[]}});
    if(section==='destinations')return r.fulfill({json:{results:[],count:0,hasNext:false,capabilities:{}}});
    if(section==='sources')return r.fulfill({json:{sources:[],routes:[],capabilities:{}}});
    if(section)return r.fulfill({json:{usage:{allowance:{effective_plan:'free',events_remaining:100}},metrics:null}});
    return r.fulfill({json:{user:{id:"70ab5928-40d4-4d30-8f20-9f75851fc912",public_id:"70ab5928-40d4-4d30-8f20-9f75851fc912",email:'fixture@example.invalid'},capabilities:{},memberships:[{account_id:account,account_name:'Fixture Workspace',role:'owner'}],projects:[{id:project,account_id:account,account_name:'Fixture Workspace',name:'Fixture Project',slug:'fixture-project',environment:'production',role:'owner',is_active:true}]}});
  });
  await page.goto('/dashboard?mode=production&section=overview');
  await page.getByRole('button',{name:'Collapse sidebar'}).click();
  await page.reload();
  await expect(page.getByRole('button',{name:'Expand sidebar'})).toBeVisible();
  await page.keyboard.press('Control+k');
  const search=page.getByRole('combobox',{name:'Search pages'});
  await search.fill('delivery inspector');
  await search.press('Enter');
  await expect(page.getByLabel('Time range',{exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Expand sidebar'}).click();
  const rangeRequest=page.waitForRequest(req=>new URL(req.url()).searchParams.has('from_date'));
  await page.getByLabel('Time range',{exact:true}).selectOption('today');
  const range=new URL((await rangeRequest).url()).searchParams;
  expect(range.get('from_date')).toEqual(range.get('to_date'));
  expect(range.get('page')).toEqual('1');
  expect(range.get('project')).toEqual(project);
  await page.getByLabel('Time range',{exact:true}).selectOption('custom');
  const yesterday=new Date(Date.now()-86400000).toISOString().slice(0,10);
  await page.getByLabel('To',{exact:true}).fill(yesterday);
  await expect(page.getByRole('button',{name:'Apply dates'})).toBeDisabled();
  await page.getByLabel('From',{exact:true}).fill(yesterday);
  const customRequest=page.waitForRequest(req=>new URL(req.url()).searchParams.get('to_date')===yesterday);
  await page.getByRole('button',{name:'Apply dates'}).click();
  expect(new URL((await customRequest).url()).searchParams.get('from_date')).toEqual(yesterday);
  await page.getByLabel('Time range',{exact:true}).selectOption('all');
  await page.keyboard.press('Meta+k');
  await search.fill('does-not-exist');
  await expect(page.getByText('No matching pages')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(search).not.toBeVisible();
  await page.locator('nav').getByRole('button',{name:/Delivery Inspector/}).click();
  await expect(page.getByText(event,{exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Pause',exact:true}).click();
  await expect(page.getByRole('button',{name:'Resume',exact:true})).toBeVisible();
  await page.getByText(event,{exact:true}).click();
  await expect(page.getByTestId("inspector-payload")).toHaveText('{ "fixture": "private" }');
  const request=page.waitForRequest(req=>new URL(req.url()).searchParams.get('q')==='invoice.denied');
  // Force the retained query state change with the drawer open. No SSE event
  // or fresh session bootstrap can signal the denial in this paused fixture.
  await page.getByPlaceholder(/Search event IDs, types, destination, idempotency or HTTP status/).fill('invoice.denied',{force:true});
  await request;
  // The shared primary-resource gate hides the denied Inspector section and
  // presents the visible retry status instead; assert both states and no data.
  await expect(page.getByRole('status').filter({hasText:'Project data is temporarily unavailable.'})).toBeVisible();
  await expect(page.getByText('Live access expired or unavailable.',{exact:true})).toHaveCount(1);
  await expect(page.getByTestId("inspector-payload")).toHaveCount(0);
  await expect(page.getByText(/"fixture"\s*:\s*"private"/)).toHaveCount(0);
  await expect(page.getByText(event,{exact:true})).toHaveCount(0);
});
