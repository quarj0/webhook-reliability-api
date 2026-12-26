import { expect, test } from "@playwright/test";
const feed={rates:{USD:0.08,EUR:0.07,updatedAt:"2026-11-11T00:00:00Z"}};
test.beforeEach(async ({page})=>{
  await page.route("**/api/public-billing-catalog",route=>route.fulfill({status:503,json:{detail:"Unavailable"}}));
});
test("pricing defaults to published USD list estimate without fetching rates",async({page})=>{
 let lookups=0;await page.route("**/api/display-currency",route=>{lookups++;return route.fulfill({json:feed});});
 await page.goto("/pricing");
 const cards=page.getByRole("region",{name:"Plan benefits and limits"});
 await expect(cards.getByText("USD 16.99",{exact:true})).toBeVisible();
 await expect(page.getByRole("radio",{name:/^USD/})).toBeChecked();
 await expect(page.getByText("All payments are charged in GHS.",{exact:true})).toHaveCount(1);
 await expect(page.getByText(/not a checkout quote/)).toBeVisible(); expect(lookups).toBe(0);
});
test("pricing preserves plan limits, currency choices and responsive amounts", async({page})=>{
 await page.route("**/api/display-currency",route=>route.fulfill({json:feed}));
 await page.goto("/pricing");const cards=page.getByRole("region",{name:"Plan benefits and limits"});
 const plan=(name:string)=>cards.locator("article").filter({has:page.getByRole("heading",{name,exact:true})});
 const free=plan("Free"),flex=plan("Flex"),team=plan("Team");
 await expect(free).toContainText("50,000 events / month");await expect(free).toContainText("1 active project");
 await expect(free).toContainText("7-day terminal delivery history");await expect(free).toContainText("Incoming signature verification");
 await expect(free).toContainText("manual DLQ replay");await expect(free).toContainText("Email alerts");
 await expect(flex).toContainText("25,000 prepaid events");await expect(flex).toContainText("30-day terminal delivery history");
 await expect(flex).toContainText("Unused active credits carry forward");await expect(flex).toContainText("Routing rules");
 await expect(team).toContainText("250,000 events / 30 days");await expect(team).toContainText("90-day terminal delivery history");
 await expect(team).toContainText("Unused events expire");await expect(team).toContainText("Optional automatic renewal");
 await expect(team).toContainText("Custom webhook delivery alerts");
 await expect(cards.getByRole("heading")).toHaveText(["Free","Flex","Team"]);
 const option=(code:string)=>page.locator(".currency-option",{hasText:code});
 await option("EUR").click();await expect(team.getByText("≈ EUR 14.87",{exact:true})).toBeVisible();await expect(flex.getByText("≈ EUR 2.62",{exact:true})).toBeVisible();
 await page.getByText("About currency conversion",{exact:true}).click();
 await expect(page.getByText(/Reference rates dated 2026-11-11/)).toBeVisible();await expect(page.getByText(/Your bank converts the charge/)).toBeVisible();
 await option("USD").click();await expect(team.getByText("USD 16.99",{exact:true})).toBeVisible();
 await expect(page.getByText("Choose GHS or EUR to see estimated equivalents.")).toBeVisible();
 for(const width of [320,360,390,430,768,1024,1440]){await page.setViewportSize({width,height:900});await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)).toBeLessThanOrEqual(3);}
 await page.reload();await expect(page.getByRole("radio",{name:/^USD/})).toBeChecked();
 await option("GHS").click();await expect(team.getByText("≈ GHS 212.38",{exact:true})).toBeVisible();await expect(flex.getByText("≈ GHS 37.38",{exact:true})).toBeVisible();
});
test("retired automatic preference falls back to USD",async({page})=>{
 await page.addInitScript(()=>localStorage.setItem("hookstride:display-currency:v1","auto"));
 await page.route("**/api/display-currency",route=>route.fulfill({json:feed}));await page.goto("/pricing");
 await expect(page.getByRole("radio",{name:/^USD/})).toBeChecked();await expect(page.getByRole("region",{name:"Plan benefits and limits"}).getByText("USD 16.99",{exact:true})).toBeVisible();
});
test("failed conversion keeps published USD estimates usable",async({page})=>{
 await page.route("**/api/display-currency",route=>route.fulfill({status:503,json:{}}));await page.goto("/pricing");
 await page.locator(".currency-option",{hasText:"GHS"}).click();
 await expect(page.getByRole("region",{name:"Plan benefits and limits"}).getByText("USD 16.99",{exact:true})).toBeVisible();
 await page.getByText("About currency conversion",{exact:true}).click();
 await expect(page.locator(".currency-info").getByText("Conversion is unavailable. USD list prices are shown.",{exact:true})).toBeVisible();
});
test("saved GHS preference requests one rate feed",async({page})=>{
 let lookups=0;await page.addInitScript(()=>localStorage.setItem("hookstride:display-currency:v1","GHS"));
 await page.route("**/api/display-currency",route=>{lookups++;return route.fulfill({json:feed});});await page.goto("/pricing");
 await expect(page.getByRole("radio",{name:/^GHS/})).toBeChecked();const cards=page.getByRole("region",{name:"Plan benefits and limits"});
 await expect(cards.getByText("≈ GHS 212.38",{exact:true})).toBeVisible();expect(lookups).toBe(1);
 await page.locator(".currency-option",{hasText:"USD"}).click();await expect(cards.getByText("USD 16.99",{exact:true})).toBeVisible();expect(lookups).toBe(1);
});
test("legacy comparison deep link stays usable and full pricing is reachable",async({page})=>{
 await page.goto("/#plan-comparison");const cards=page.getByRole("region",{name:"Plan benefits and limits"});await expect(cards).toHaveAttribute("id","plan-comparison");
 await expect(cards.getByRole("heading")).toHaveText(["Free","Flex","Team"]);
 for(const width of [320,390,768,1366]){await page.setViewportSize({width,height:768});expect(await cards.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(3);}
 await page.getByRole("link",{name:/Open full pricing/}).click();await expect(page).toHaveURL(/\/pricing$/);
});
test("pricing nav and amount units stay usable at each viewport",async({page})=>{
 await page.route("**/api/display-currency",route=>route.fulfill({json:feed}));
 for(const width of [320,390,768,1024,1366]){
  await page.setViewportSize({width,height:768});await page.goto("/");
  await (async()=>{const desktop=page.getByRole("navigation",{name:"Main navigation"});if(await desktop.isVisible()) await desktop.getByRole("link",{name:"Pricing",exact:true}).click();else {await page.locator(".public-mobile-nav summary").click();await page.getByRole("navigation",{name:"Mobile navigation"}).getByRole("link",{name:"Pricing",exact:true}).click();}})();await expect(page).toHaveURL(/\/pricing$/);
  await expect(page.getByRole("heading",{name:/Predictable webhook pricing/})).toBeInViewport();
  for(const currency of ["USD","EUR","GHS"]){
   await page.locator(".currency-option",{hasText:currency}).click();
   const cards=page.getByRole("region",{name:"Plan benefits and limits"}),team=cards.locator("article").filter({has:page.getByRole("heading",{name:"Team",exact:true})});
   await expect(team.locator(".pricing-price")).toContainText(currency==="USD"?"USD 16.99":new RegExp("≈ "+currency));
   await expect.poll(()=>cards.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(3);
   const sizes=await cards.locator(".pricing-price").evaluateAll(nodes=>nodes.map(node=>node.scrollWidth-node.clientWidth));expect(sizes.every(size=>size<=3)).toBe(true);
  }
 }
});
