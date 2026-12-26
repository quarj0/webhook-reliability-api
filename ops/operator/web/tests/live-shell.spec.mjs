import {expect,test} from '@playwright/test';
import {readFile} from 'node:fs/promises';

test('new navigation renders only verified legacy aggregates and honest unavailable controls',async({page,request},info)=>{
  await request.get('/__fixture__/reset');
  const errors=[];page.on('pageerror',error=>errors.push(error.message));
  const result=await page.goto('/');expect(result.status()).toBe(200);
  expect(result.headers()['content-security-policy']).toMatch(/script-src 'self' 'sha256-/);
  await expect(page.getByText('Production · Live report')).toBeVisible();
  await expect(page.getByText('Accepted events',{exact:true})).toBeVisible();
  await expect(page.getByText('203',{exact:true})).toBeVisible();
  await expect(page.getByText('Webhook delivery by acceptance date (Django records)')).toBeVisible();
  await expect(page.getByText(/not the full Go fleet/)).toBeVisible();
  await page.getByRole('button',{name:'Today',exact:true}).click();
  await expect(page.getByText('29',{exact:true}).first()).toBeVisible();
  const downloadPromise=page.waitForEvent('download');
  await page.getByRole('button',{name:'Export CSV'}).click();
  const download=await downloadPromise;
  expect(download.suggestedFilename()).toBe('hookstride-django-delivery-1d.csv');
  expect(await readFile(await download.path(),'utf8')).toBe('date,accepted,delivered,failed,recovered\n2026-12-01,29,25,1,0');
  async function navigate(name){if(info.project.name==='mobile')await page.getByRole('button',{name:'Toggle navigation'}).click();await page.getByRole('button',{name:new RegExp(name,'i')}).click()}
  await navigate('Billing & Refunds');
  await expect(page.getByText('Confirmed charges',{exact:true})).toBeVisible();
  await expect(page.getByText('Individual refund records and decisions are not connected. No refund action can be submitted here.')).toBeVisible();
  await expect(page.getByRole('button',{name:/Approve|Dismiss|Reviewed/})).toHaveCount(0);
  await navigate('Workspaces & Tenants');
  await expect(page.getByText(/Workspace inventory and new administrative actions are not connected/)).toBeVisible();
  await navigate('Support Inbox');
  await expect(page.getByText(/Ticket threads, claims, replies and resolution are available/)).toBeVisible();
  await navigate('Incidents & Status');
  await expect(page.getByText('Incident reporting and publication are not connected.')).toBeVisible();
  await navigate('Delivery & Polling');
  await expect(page.getByText('Consumer group telemetry is not connected.')).toBeVisible();
  await expect(page.getByText('The receiver reported a server failure.')).toBeVisible();
  await expect(page.getByText(/Go fleet diagnostics are unavailable/)).toBeVisible();
  await expect(page.getByRole('button',{name:/Pause|Replay|Resume/})).toHaveCount(0);
  const readCount=async()=>((await (await request.get('/__fixture__/requests')).json()).filter(x=>x.path==='/internal/operator/delivery/')).length;
  const before=await readCount();
  await page.getByRole('button',{name:'Refresh',exact:true}).click();
  await expect.poll(readCount).toBeGreaterThan(before);
  await expect(page.getByText('The receiver reported a server failure.')).toBeVisible();
  await request.get('/__fixture__/deny');
  await page.getByRole('button',{name:'Refresh diagnostics'}).click();
  await expect(page.getByText(/Operator access not verified/)).toBeVisible();
  await expect(page.getByText('The receiver reported a server failure.')).toHaveCount(0);
  await request.get('/__fixture__/reset');
  await navigate('Overview');
  await request.get('/__fixture__/deny');
  await page.getByRole('button',{name:'Refresh',exact:true}).click();
  await expect(page.getByText(/Operator access not verified/)).toBeVisible();
  await expect(page.getByRole('button',{name:'Export CSV'})).toBeDisabled();
  await expect(page.getByText('29',{exact:true})).toHaveCount(0);
  expect((await (await request.get('/__fixture__/requests')).json()).every(x=>x.method==='GET')).toBeTruthy();
  expect(errors).toEqual([]);
});

test('explicit legacy staff/report links remain protected and usable',async({page,request})=>{
  await request.get('/__fixture__/reset');
  expect((await request.get('/?unsigned=1')).status()).toBe(403);
  expect((await request.get('/legacy?unsigned=1')).status()).toBe(403);
  expect((await request.get('/overview?unsigned=1')).status()).toBe(403);
  await page.goto('/');
  await page.getByRole('main').getByRole('link',{name:'Open live staff console'}).click();
  await expect(page).toHaveURL(/\/legacy$/);
  await expect(page.getByRole('link',{name:'New operations console'})).toBeVisible();
  await page.getByRole('link',{name:'Business reports & metrics'}).click();
  await expect(page).toHaveURL(/\/overview$/);
  await expect(page.getByRole('link',{name:'Support & customers'})).toHaveAttribute('href','/legacy');
  await page.getByRole('link',{name:'Support & customers'}).click();
  await expect(page).toHaveURL(/\/legacy$/);
});


test('default automatic overview refresh also refreshes delivery diagnostics',async({page,request},info)=>{
  await request.get('/__fixture__/reset');
  await page.clock.install();
  await page.goto('/');
  await expect(page.getByText('Production · Live report')).toBeVisible();
  if(info.project.name==='mobile')await page.getByRole('button',{name:'Toggle navigation'}).click();
  await page.getByRole('button',{name:/Delivery & Polling/i}).click();
  await expect(page.getByText('The receiver reported a server failure.')).toBeVisible();
  await expect(page.getByRole('button',{name:'Auto 60s'})).toBeVisible();
  const readCount=async()=>((await (await request.get('/__fixture__/requests')).json()).filter(x=>x.path==='/internal/operator/delivery/')).length;
  const before=await readCount();
  await page.clock.fastForward(61_000);
  await expect.poll(readCount).toBeGreaterThan(before);
  await expect(page.getByText('The receiver reported a server failure.')).toBeVisible();
  await expect(page.getByText(/Diagnostics updated/)).toBeVisible();
});


test('new operator shell against an older backend never fabricates delivery metrics',async({page,request},info)=>{
  await request.get('/__fixture__/reset');
  await request.get('/__fixture__/legacy-backend');
  await page.goto('/');
  await expect(page.getByText('Production · Live report')).toBeVisible();
  if(info.project.name==='mobile')await page.getByRole('button',{name:'Toggle navigation'}).click();
  await page.getByRole('button',{name:/Delivery & Polling/i}).click();
  await expect(page.getByText('Legacy delivery report unavailable. Retry diagnostics.')).toBeVisible();
  await expect(page.getByText('No retained failed legacy deliveries in this page and period.')).toHaveCount(0);
  await expect(page.getByText('The receiver reported a server failure.')).toHaveCount(0);
  for(const label of ['Due records','Scheduled retry','In progress','Failed events']) {
    await expect(page.getByText(label,{exact:true}).locator('xpath=..').getByText('—',{exact:true})).toBeVisible();
  }
  await expect(page.getByRole('button',{name:/Pause|Replay|Resume/})).toHaveCount(0);
  expect((await (await request.get('/__fixture__/requests')).json()).every(x=>x.method==='GET')).toBeTruthy();
});
