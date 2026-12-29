import { expect, test } from "@playwright/test";

test("new navigation retains all previous discoverable routes, keyboard and touch", async ({ page, isMobile }) => {
 await page.setViewportSize({width:isMobile?320:1366,height:768});
 await page.goto("/tools/webhook-signature-generator");
 const nav = page.getByRole("navigation",{name:isMobile?"Mobile navigation":"Main navigation"});
 if(isMobile){const toggle=page.locator(".public-mobile-nav summary"); await expect(toggle).toBeVisible(); await toggle.tap();}
 for(const [name,href] of [["How it works","/how-it-works"],["Integrations","/integrations"],["Pricing","/pricing"],["Docs","/docs"],["Compare","/compare"]] as const){await expect(nav.getByRole("link",{name,exact:true})).toHaveAttribute("href",href);}
 const footer=page.getByRole("navigation",{name:"Footer navigation"});
 for(const href of ["/security","/compare","/use-cases","/tools","/guides/at-least-once-delivery-and-idempotency"]) await expect(footer.locator('a[href="'+href+'"]')).toBeVisible();
 expect(await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)).toBeLessThanOrEqual(3);
 if(isMobile){await page.locator(".public-mobile-nav summary").tap();await expect(nav).toBeHidden();}
 else {const first=nav.getByRole("link",{name:"How it works"});await first.focus();await expect(first).toBeFocused();}
});
