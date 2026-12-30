import {expect,test} from "@playwright/test";
const catalog={schema_version:1,currency:"GHS",free:{monthly_event_quota:1000},flex:{amount_minor:3000,credits_per_purchase:10000},team:{amount_minor:9900,monthly_event_quota:100000,period_days:30}};
const feed={rates:{USD:0.08,EUR:0.07,updatedAt:"2026-11-11T00:00:00Z"}};
for(const path of ["/#pricing","/pricing"]) {
 test(`catalog and display currency use verified GHS amounts: ${path}`,async({page})=>{
  await page.route("**/api/public-billing-catalog",route=>route.fulfill({json:catalog}));
  await page.route("**/api/display-currency",route=>route.fulfill({json:feed}));
  await page.goto(path);
  const cards=page.getByRole("region",{name:"Plan benefits and limits"});
  await expect(cards).toContainText("1,000");await expect(cards).toContainText("10,000");await expect(cards).toContainText("100,000");
  await expect(cards).not.toContainText("250,000");
  for(const currency of ["GHS","USD","EUR"]){
   await page.getByRole("radio",{name:new RegExp("^"+currency)}).click();
   await expect(page.getByRole("radio",{name:new RegExp("^"+currency)})).toBeChecked();
   await expect(cards.getByText(new RegExp(currency+"\\s+"+(currency==="GHS"?"99":currency==="USD"?"7\\.92":"6\\.93")))).toBeVisible();
  }
  await page.reload();await expect(page.getByRole("radio",{name:/^EUR/})).toBeChecked();
  for(const width of [320,390,768,1366]){await page.setViewportSize({width,height:768});expect(await cards.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(3);}
 });
}
test("failed currency conversion preserves genuine GHS catalog price",async({page})=>{
 await page.route("**/api/public-billing-catalog",route=>route.fulfill({json:catalog}));
 await page.route("**/api/display-currency",route=>route.fulfill({status:503,json:{}}));
 await page.goto("/pricing");
 const cards=page.getByRole("region",{name:"Plan benefits and limits"});
 await expect(cards.getByText(/GHS\s+99/)).toBeVisible();
 await expect(cards).not.toContainText("USD 16.99");
});
