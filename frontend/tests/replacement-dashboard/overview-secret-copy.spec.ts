import { test, expect, type BrowserContext, type Page } from '@playwright/test';
import { createCipheriv, createHash, randomBytes } from 'node:crypto';
import { overviewSecretProject as project, overviewSecretSecond as second, overviewSecretDestination as destination,
  overviewSecretPolling as polling, overviewSecretUnknown as unknown, overviewSecretA as secretA, overviewSecretB as secretB }
  from './overview-secret-copy-fixture.mjs';

const origin='https://127.0.0.1:3215';
const overview='/dashboard?mode=production&section=overview';
const fixtureToken=(scenario:string)=>'whrctl_fixture_overviewsecret_'+scenario+'_'+randomBytes(8).toString('hex');
function cookie(scenario:string){
  const secret=process.env.HOOKSTRIDE_SESSION_SECRET||'replacement-dashboard-test-only-session-secret-123456789';
  const iv=randomBytes(12),cipher=createCipheriv('aes-256-gcm',createHash('sha256').update(secret).digest(),iv);
  const body=Buffer.concat([cipher.update(JSON.stringify({version:1,token:fixtureToken(scenario),expiresAt:Date.now()+1_800_000})),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),body]).toString('base64url');
}
async function session(context:BrowserContext,scenario:string){
  await context.addCookies([{name:'hookstride_web_session',value:cookie(scenario),url:origin,httpOnly:true}]);
}
const row=(page:Page)=>page.getByRole('row').filter({hasText:'HTTP fixture receiver'});
const copy=(page:Page)=>row(page).getByRole('button',{name:'Copy Signing Secret',exact:true});
const writes=(page:Page)=>{
  const data:Record<string,unknown>[]=[];
  page.on('request',request=>{if(request.method()==='POST'&&new URL(request.url()).pathname==='/api/dashboard/live') data.push(request.postDataJSON());});
  return data;
};
async function noSecret(page:Page){
  expect(await page.evaluate(()=>JSON.stringify({text:document.body.textContent,local:{...localStorage},session:{...sessionStorage},url:location.href})))
    .not.toMatch(/whsec_synthetic_overview_actor_[ab]/);
}
async function open(page:Page){
  await page.goto(origin+overview);
  await expect(page.getByRole('heading',{name:'Configured Destination Endpoints'})).toBeVisible();
  await expect(row(page)).toBeVisible();
}
const reveal={destination_action:'reveal',project_id:project,destination_id:destination};

test('actual BFF Overview copy obtains exact secret only on explicit authorized HTTP action; other transports and roles stay closed',async({browser,request})=>{
  const context=await browser.newContext({ignoreHTTPSErrors:true,viewport:{width:390,height:844}});
  try{
    await session(context,'fresh');
    await context.grantPermissions(['clipboard-read','clipboard-write'],{origin});
    const page=await context.newPage(),operations=writes(page);
    await open(page);
    const inventory=await page.request.get(origin+'/api/dashboard/live?section=destinations&project='+project);
    expect(inventory.status()).toBe(200);expect(await inventory.text()).not.toContain(secretA);
    expect(await row(page).textContent()).not.toContain('whsec_');
    await expect(page.getByRole('row').filter({hasText:'Polling fixture receiver'}).getByRole('button',{name:'Copy Signing Secret'})).toHaveCount(0);
    await expect(page.getByRole('row').filter({hasText:'Legacy unknown transport'}).getByRole('button',{name:'Copy Signing Secret'})).toHaveCount(0);
    await expect(copy(page)).toBeEnabled();expect(operations).toEqual([]);
    await copy(page).click();
    await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe(secretA);
    expect(operations).toEqual([reveal]);await noSecret(page);
    await expect(page.getByRole('dialog')).toHaveCount(0);
  }finally{await context.close();}
  for(const scenario of ['viewer','legacy']){
    const denied=await browser.newContext({ignoreHTTPSErrors:true});
    try{
      await session(denied,scenario);const page=await denied.newPage(),operations=writes(page);
      await open(page);await expect(copy(page)).toBeDisabled();expect(operations).toEqual([]);await noSecret(page);
    }finally{await denied.close();}
  }
  const post=(scenario:string,body:Record<string,unknown>)=>request.post(origin+'/api/dashboard/live',
    {ignoreHTTPSErrors:true,headers:{Cookie:'hookstride_web_session='+cookie(scenario),Origin:origin},data:body});
  expect((await post('viewer',reveal)).status()).toBe(403);
  expect((await post('fresh',{...reveal,project_id:second})).status()).toBe(404);
  for(const id of [polling,unknown])expect((await post('fresh',{...reveal,destination_id:id})).status()).toBe(404);
  const wrong=await post('wrongreceipt',reveal);expect(wrong.status()).toBe(503);expect(await wrong.text()).not.toContain(secretA);
});

for(const method of ['totp','email'] as const)test('Overview '+method+' verification remains in-dashboard, cancel and invalid proof never copy',async({browser})=>{
  const context=await browser.newContext({ignoreHTTPSErrors:true});
  try{
    await session(context,method);await context.grantPermissions(['clipboard-read','clipboard-write'],{origin});
    const page=await context.newPage(),operations=writes(page);
    await open(page);await page.evaluate(()=>navigator.clipboard.writeText('fixture-sentinel'));
    await copy(page).click();
    const dialog=page.getByRole('dialog',{name:'Verify signing-secret action'});
    await expect(dialog).toBeVisible();expect(operations).toEqual([reveal]);
    const start=dialog.getByRole('button',{name:method==='email'?'Send verification code':'Continue with authenticator'});
    await expect(start).toBeFocused();
    await dialog.getByRole('button',{name:'Cancel'}).click();
    await expect(dialog).toHaveCount(0);await expect(copy(page)).toBeFocused();
    await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe('fixture-sentinel');
    await copy(page).click();await start.click();
    expect(operations.slice(0,3)).toEqual([reveal,reveal,{destination_action:'challenge',project_id:project,destination_id:destination,
      operation:'reveal',expected_updated_at:'2026-12-29T00:00:00Z'}]);
    const input=dialog.getByLabel('Verification code');
    await expect(input).toBeFocused();
    await input.fill(method==='totp'?'000000':'00000000');
    await dialog.getByRole('button',{name:'Verify and copy'}).click();
    await expect(dialog.getByRole('alert')).toContainText('Invalid or expired code');
    await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe('fixture-sentinel');
    await input.fill(method==='totp'?'123456':'12345678');
    await dialog.getByRole('button',{name:'Verify and copy'}).click();
    await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe(secretA);
    await expect(dialog).toHaveCount(0);await expect(page).toHaveURL(/section=overview/);await noSecret(page);
    expect(operations).toHaveLength(5);
    expect(operations[4]).toMatchObject({...reveal,challenge:'77777777-7777-4777-8777-777777777777'});
  }finally{await context.close();}
});

test('Overview denied or unavailable clipboard remains masked and never retries automatically',async({browser})=>{
  for(const scenario of ['denied','fresh']){
    const context=await browser.newContext({ignoreHTTPSErrors:true});
    try{
      await session(context,scenario);
      const page=await context.newPage(),operations=writes(page);
      if(scenario==='fresh')await page.addInitScript(()=>{Object.defineProperty(navigator.clipboard,'writeText',{value:async()=>{throw new DOMException('Clipboard unavailable','NotAllowedError');}});});
      await open(page);await copy(page).click();
      await expect(page.getByText(scenario==='denied'?'Signing secret unavailable':'Clipboard Unavailable',{exact:true})).toBeVisible();
      if(scenario==='fresh')await expect(page.getByText('Open Destinations and choose Reveal Signing Secret to copy the displayed value manually.')).toBeVisible();
      await expect(copy(page)).toBeEnabled();await noSecret(page);expect(operations).toEqual([reveal]);
    }finally{await context.close();}
  }
});

for(const transition of ['navigation','project','mode-account'] as const)test('late Overview secret receipt is discarded after '+transition+' scope change',async({browser})=>{
  const context=await browser.newContext({ignoreHTTPSErrors:true});
  let release:()=>void=()=>{};
  try{
    await session(context,transition==='project'?'switch':'fresh');
    await context.grantPermissions(['clipboard-read','clipboard-write'],{origin});
    const page=await context.newPage(),operations=writes(page);
    await page.addInitScript(()=>{
      const original=navigator.clipboard.writeText.bind(navigator.clipboard);
      const trace:string[]=[];
      Object.defineProperty(window,'__fixtureClipboardTrace',{value:trace});
      Object.defineProperty(navigator.clipboard,'writeText',{value:(text:string)=>{trace.push(text);return original(text);}});
    });
    await open(page);await page.evaluate(()=>navigator.clipboard.writeText('fixture-sentinel'));
    let received=false, complete:()=>void=()=>{};
    const hold=new Promise<void>(resolve=>{release=resolve;});
    const served=new Promise<void>(resolve=>{complete=resolve;});
    await page.route('**/api/dashboard/live',async route=>{
      if(route.request().method()!=='POST'||route.request().postDataJSON().destination_action!=='reveal'||received)return route.continue();
      const response=await route.fetch();expect(response.status()).toBe(200);
      received=true;await hold;
      try{await route.fulfill({response});}catch{/* Navigation or teardown may cancel the old request. */}
      finally{complete();}
    });
    await copy(page).click();
    await expect.poll(()=>received).toBe(true);
    await expect(copy(page)).toBeDisabled();
    if(transition==='navigation'){
      await page.locator('nav').getByRole('button',{name:/Destinations/}).click();
      await expect(page.getByRole('heading',{name:'HTTP fixture receiver'})).toBeVisible();
    }else if(transition==='project'){
      await page.locator('aside select').selectOption(second);
      await expect(page.getByText('No destination endpoints registered in this environment yet.')).toBeVisible();
    }else{
      await page.locator('aside').getByRole('button',{name:'Testing',exact:true}).click();
      await expect(page).toHaveURL(/mode=testing/);
      await session(context,'actorb');
      const refreshed=page.waitForResponse(async response=>{
        if(response.status()!==200||new URL(response.url()).pathname!=='/api/dashboard/live'||new URL(response.url()).search)return false;
        return (await response.json()).user?.public_id==='bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
      });
      await page.locator('aside').getByRole('button',{name:'Production',exact:true}).click();await refreshed;
      await expect(row(page)).toBeVisible();
    }
    release();await served;
    if(transition==='navigation'){
      await page.locator('nav').getByRole('button',{name:'Overview',exact:true}).click();
      await expect(copy(page)).toBeEnabled();
    }else if(transition==='project'){
      await page.locator('aside select').selectOption(project);
      await expect(copy(page)).toBeEnabled();
    }
    await page.evaluate(()=>new Promise<void>(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
    await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe('fixture-sentinel');
    await noSecret(page);await expect(page.getByRole('dialog',{name:'Verify signing-secret action'})).toHaveCount(0);
    if(transition==='mode-account'){
      await expect(copy(page)).toBeEnabled();await copy(page).click();
      await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe(secretB);await noSecret(page);
      expect(operations).toEqual([reveal,reveal]);
    }else expect(operations).toEqual([reveal]);
    expect(await page.evaluate(()=>Reflect.get(window,'__fixtureClipboardTrace')))
      .toEqual(transition==='mode-account'?['fixture-sentinel',secretB]:['fixture-sentinel']);
  }finally{release();await context.close();}
});

test('previously revealed Destination secret is concealed on Overview and on return; real expiry still hides it',async({browser})=>{
  const context=await browser.newContext({ignoreHTTPSErrors:true});
  try{
    await session(context,'fresh');const page=await context.newPage(),operations=writes(page);
    await page.goto(origin+'/dashboard?mode=production&section=destinations');
    const httpCard=page.getByRole('heading',{name:'HTTP fixture receiver'}).locator('xpath=ancestor::div[contains(@class,"rounded-xl")][1]');
    const revealButton=httpCard.getByRole('button',{name:'Reveal Signing Secret',exact:true});
    await revealButton.click();
    await expect(page.getByTestId('one-time-destination-secret')).toHaveText(secretA);
    expect(await page.evaluate(()=>JSON.stringify({local:{...localStorage},session:{...sessionStorage}}))).not.toContain(secretA);
    await page.locator('nav').getByRole('button',{name:'Overview',exact:true}).click();
    await expect(row(page)).toBeVisible();await noSecret(page);
    await page.locator('nav').getByRole('button',{name:/Destinations/}).click();
    await expect(revealButton).toBeEnabled();await noSecret(page);
    await expect(page.getByTestId('one-time-destination-secret')).toHaveCount(0);
    // Fake only the browser clock; actual BFF reveal is still performed.
    await page.clock.install();
    await revealButton.click();await expect(page.getByTestId('one-time-destination-secret')).toHaveText(secretA);
    await page.clock.fastForward(61_000);
    await expect(page.getByTestId('one-time-destination-secret')).toHaveCount(0);
    await noSecret(page);expect(operations).toEqual([reveal,reveal]);
  }finally{await context.close();}
});

test('clipboard result from an abandoned Overview project cannot show stale success or fallback',async({browser})=>{
  for(const result of ['reject','resolve']){
    const context=await browser.newContext({ignoreHTTPSErrors:true});
    try{
      await session(context,'switch');
      const page=await context.newPage(),operations=writes(page);
      await page.addInitScript(()=>{
        Object.defineProperty(navigator.clipboard,'writeText',{value:()=>new Promise<void>((resolve,reject)=>{
          Object.defineProperty(window,'__fixtureCompleteClipboard',{configurable:true,value:(success:boolean)=>success?resolve():reject(new DOMException('Clipboard unavailable','NotAllowedError'))});
        })});
      });
      await open(page);await copy(page).click();
      await expect.poll(()=>page.evaluate(()=>typeof Reflect.get(window,'__fixtureCompleteClipboard'))).toBe('function');
      await page.locator('aside select').selectOption(second);
      await expect(page.getByText('No destination endpoints registered in this environment yet.')).toBeVisible();
      await page.evaluate(success=>Reflect.get(window,'__fixtureCompleteClipboard')(success),result==='resolve');
      await page.locator('aside select').selectOption(project);
      await expect(copy(page)).toBeEnabled();
      await expect(page.getByText('Clipboard Unavailable',{exact:true})).toHaveCount(0);
      await expect(copy(page).locator('.lucide-check')).toHaveCount(0);
      await noSecret(page);expect(operations).toEqual([reveal]);
    }finally{await context.close();}
  }
});
