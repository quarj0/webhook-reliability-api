import { expect, test } from "@playwright/test";
const paths=["/security","/compare/build-vs-buy","/use-cases","/use-cases/saas-webhooks","/use-cases/incoming-webhooks","/use-cases/booking-order-payment-events","/guides/at-least-once-delivery-and-idempotency"];
for(const path of paths){
 test("public acquisition route "+path,async({page})=>{
  await page.route("https://status.hookstride.com/**",route=>route.abort());
  const response=await page.goto(path,{waitUntil:"domcontentloaded"});
  expect(response?.status()).toBe(200);
  await expect(page.locator("main h1")).toHaveCount(1);
  await expect(page.locator('link[rel="canonical"]')).toHaveAttribute("href","https://hookstride.com"+path);
  await expect(page.getByRole("link",{name:"Start free →",exact:true})).toBeVisible();
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1)).toBe(true);
 });
}
test("homepage provides the actual send request and resource links",async({page})=>{
 await page.route("https://status.hookstride.com/**",route=>route.abort());
 await page.goto("/",{waitUntil:"domcontentloaded"});
 await expect(page.getByRole("button",{name:"Copy",exact:true})).toBeVisible();
 await expect(page.getByRole("main").locator("pre").first()).toContainText("/api/v2/events/");
 await expect(page.getByRole("region",{name:/illustrative delivery flow/i}).getByRole("button")).toHaveCount(4);
 await expect(page.locator("footer").getByRole("link",{name:"Security model"})).toHaveAttribute("href","/security");
});
