import {expect,test} from "@playwright/test";
test("public nav exposes core routes with keyboard and touch",async({page,isMobile})=>{
 await page.setViewportSize({width:isMobile?320:1366,height:768}); await page.goto("/tools/webhook-signature-generator");
 const nav=page.getByRole("navigation",{name:isMobile?"Mobile navigation":"Main navigation",exact:true});
 if(isMobile){const trigger=page.getByLabel("Open site navigation");await trigger.tap();await expect(nav).toBeVisible();}
 for(const [name,href] of [["How it works","/how-it-works"],["Integrations","/integrations"],["Pricing","/pricing"],["Docs","/docs"],["Compare","/compare"]]) await expect(nav.getByRole("link",{name,exact:true})).toHaveAttribute("href",href);
 if(!isMobile){await nav.getByRole("link",{name:"Docs",exact:true}).focus();await expect(nav.getByRole("link",{name:"Docs",exact:true})).toBeFocused();}
 const box=await nav.boundingBox();expect(box!.x).toBeGreaterThanOrEqual(0);expect(box!.x+box!.width).toBeLessThanOrEqual(page.viewportSize()!.width+1);
});
