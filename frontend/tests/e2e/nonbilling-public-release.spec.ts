import {test,expect} from "@playwright/test";
test("published CLI 1.2 guide links from legacy docs and uses safe compatibility wording",async({page,context})=>{
  await page.goto("/docs");
  await expect(page.getByRole("link",{name:"Read the complete published CLI guide."})).toHaveAttribute("href","/docs/cli");
  await page.goto("/docs/cli");
  await expect(page.getByRole("heading",{name:"Hookstride CLI & interactive console"})).toBeVisible();
  await expect(page.getByText(/published 1\.2\.0 release/i)).toBeVisible();
  await expect(page.getByText(/Published CLI 1\.2\.0 still defaults to v1 in production/i)).toBeVisible();
  await expect(page.getByRole("button",{name:"Copy uv installation"})).toBeVisible();
  const copyButton=page.getByRole("button",{name:"Copy uv installation"});
  const box=page.locator(".docs-copy-box").filter({has:copyButton});
  await expect(box.locator("pre")).toBeVisible();
  if(test.info().project.name==="chromium"){
    await context.grantPermissions(["clipboard-read","clipboard-write"]);
    await copyButton.click();
    await expect(box.getByRole("status")).toHaveText("Copied");
  }
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(await page.evaluate(()=>window.innerWidth));
});
test("CLI guide links resolve to the actual existing documentation sections",async({page})=>{
  for(const [name,path,anchor] of [
    ["Authentication & API key scopes","/docs","#authentication"],
    ["delivery recovery guidance","/docs","#delivery-recovery"],
    ["Errors & limits","/docs/reference","#errors"],
    ["Language SDKs","/docs","#language-sdks"],
  ]){
    await page.goto("/docs/cli");
    await page.getByRole("main").getByRole("link",{name,exact:true}).click();
    await expect(page).toHaveURL(url=>url.pathname===path && url.hash===anchor);
    await expect(page.locator(anchor)).toBeVisible();
  }
});
test("production changelog contains verified released entries, never development preview",async({page,request})=>{
  await page.goto("/changelog");
  await expect(page.getByRole("heading",{name:"What’s new at Hookstride."})).toBeVisible();
  await expect(page.getByRole("heading",{name:"Released updates"})).toBeVisible();
  await expect(page.getByText("Development preview · not released to production")).toHaveCount(0);
  await expect(page.getByRole("heading",{name:"Support is easier to reach"})).toBeVisible();
  await expect(page.getByRole("link",{name:"Security model",exact:true})).toHaveCount(0);
  await expect(page.getByRole("link",{name:"CLI & console",exact:true})).toHaveAttribute("href","/docs/cli");
  const sitemap=await request.get("/sitemap.xml");
  expect(sitemap.ok()).toBeTruthy();const xml=await sitemap.text();
  expect(xml).toContain("https://hookstride.com/changelog");
  expect(xml).toContain("https://hookstride.com/docs/cli");
  expect(xml).not.toContain("/cli/authorize");
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(await page.evaluate(()=>window.innerWidth));
});
