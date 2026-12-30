import {expect,test} from "@playwright/test";
import {createCipheriv,createHash,randomBytes} from "node:crypto";

const origin="https://127.0.0.1:3215";
const project="11111111-1111-4111-8111-111111111111";
function cookie(){
  const secret=process.env.HOOKSTRIDE_SESSION_SECRET||"replacement-dashboard-test-only-session-secret-123456789";
  const iv=randomBytes(12),cipher=createCipheriv("aes-256-gcm",createHash("sha256").update(secret).digest(),iv);
  const body=Buffer.concat([cipher.update(JSON.stringify({version:1,token:"whrctl_fixture_dlq_history_"+randomBytes(8).toString("hex"),expiresAt:Date.now()+1800000})),cipher.final()]);
  return Buffer.concat([iv,cipher.getAuthTag(),body]).toString("base64url");
}
test("history size reaches the scoped upstream and invalid sizes fail closed",async({request})=>{
  const url=origin+"/api/dashboard/live?section=logs&project="+project;
  const headers={Cookie:"hookstride_web_session="+cookie()};
  const read=(suffix:string)=>request.get(url+suffix,{headers,ignoreHTTPSErrors:true});
  for(const size of [5,10,20,50,100]){
    const response=await read("&page=2&page_size="+size);
    expect(response.status()).toBe(200);
    const data=await response.json();
    expect(data).toMatchObject({page:2,count:137,hasPrevious:true,hasNext:137>size*2});
    expect(data.results).toHaveLength(Math.min(size,137-size));
    expect(data.results[0].id).toBe("aaaa0000-0000-4000-8000-"+String(size+1).padStart(12,"0"));
  }
  for(const bad of ["&page_size=0","&page_size=101","&page_size=1","&page_size=5&page_size=10"])
    expect((await read(bad)).status()).toBe(400);
});
test("bottom pagination changes size, resets page and respects boundaries",async({browser})=>{
  const context=await browser.newContext({ignoreHTTPSErrors:true,viewport:{width:1366,height:768}});
  try{
    await context.addCookies([{name:"hookstride_web_session",value:cookie(),url:origin,httpOnly:true}]);
    const page=await context.newPage();
    await page.goto(origin+"/dashboard?mode=production&section=logs");
    const nav=page.getByRole("navigation",{name:"Delivery history pagination"});
    const size=nav.getByRole("combobox",{name:"Rows per page"});
    const prev=nav.getByRole("button",{name:"Previous history page"});
    const next=nav.getByRole("button",{name:"Next history page"});
    const rows=page.locator("tbody tr");
    await expect(size).toHaveValue("20");
    await expect(rows).toHaveCount(20);
    await expect(prev).toBeDisabled();
    expect(await nav.evaluate(node=>!!(node.previousElementSibling?.querySelector("table")))).toBe(true);
    await next.click();
    await expect(nav.getByText("Page 2")).toBeVisible();
    await expect(prev).toBeEnabled();
    await size.selectOption("100");
    await expect(nav.getByText("Page 1")).toBeVisible();
    await expect(rows).toHaveCount(100);
    await expect(prev).toBeDisabled();
    await next.click();
    await expect(rows).toHaveCount(37);
    await expect(next).toBeDisabled();
    await prev.click();
    await expect(rows).toHaveCount(100);
    await size.selectOption("5");
    await expect(rows).toHaveCount(5);
    await expect(nav.getByText("Page 1")).toBeVisible();
  }finally{await context.close();}
});
